from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.row_ids import FormInt, RowId
from app import household, i18n, live_user, next_page, numbers
from app.auth import require_role
from app.database import get_db, get_setting
from app.features import require_feature
from app.services import borrowings, local_day

router = APIRouter(prefix="/api")

DEFAULT_OVERDUE_DAYS = 28
MAX_OVERDUE_DAYS = 36500

# A loan is overdue when its explicit due date has passed, or — for loans
# with no due date (e.g. created via the Lend scan mode) — when it has been
# out longer than the configured fallback window. One ? param: fallback days.
# A due date is a local day, so it is compared with the local day; the time out
# is between two UTC moments and needs no zone.
def _overdue_sql(day: str, moment: str) -> str:
    return (
        "c.checked_in IS NULL AND ("
        f"  (c.due_date IS NOT NULL AND c.due_date < {day})"
        f"  OR (c.due_date IS NULL AND {moment} - julianday(c.checked_out) > ?)"
        ")"
    )


OVERDUE_CONDITION = _overdue_sql(local_day.TODAY, "julianday('now')")

# The same rule asked for a given UTC moment, for loans still out now. Three
# ? params: the moment, the moment again, fallback days.
OVERDUE_AT_CONDITION = _overdue_sql("date(?, 'localtime')", "julianday(?)")


def get_overdue_days(db) -> int:
    """Fallback overdue window in days; 0 disables the no-due-date fallback.

    So does a stored value the Settings form would refuse.
    """
    raw = (get_setting(db, "lending_overdue_days") or "").strip()
    if not raw:
        return DEFAULT_OVERDUE_DAYS
    # Disabled: make the fallback unreachable rather than branching SQL
    return numbers.whole(raw, 0, MAX_OVERDUE_DAYS) or 10**9


def get_overdue_loans(db) -> list[dict]:
    """All overdue checkouts with item and borrower context."""
    rows = db.execute(
        "SELECT c.*, i.title, i.cover_path, b.name as borrower_name, "
        "CAST(julianday('now') - julianday(c.checked_out) AS INTEGER) as days_out "
        "FROM checkouts_live c "
        "JOIN items_live i ON c.item_id = i.id "
        "JOIN borrowers_live b ON c.borrower_id = b.id "
        f"WHERE {OVERDUE_CONDITION} "
        "ORDER BY c.checked_out ASC",
        (get_overdue_days(db),),
    ).fetchall()
    return [dict(row) for row in rows]


def get_open_loans(db) -> list[dict]:
    """Every open loan (`checked_in IS NULL`) with an `overdue` flag.

    Shares OVERDUE_CONDITION and get_overdue_days with get_overdue_loans — one
    predicate, two readers — so the flag and the overdue list cannot disagree.
    `/api/v1/loans` reads this.
    """
    rows = db.execute(
        "SELECT c.id, c.item_id, i.title, b.name AS borrower_name, "
        "c.checked_out, c.due_date, "
        f"({OVERDUE_CONDITION}) AS overdue "
        "FROM checkouts_live c "
        "JOIN items_live i ON c.item_id = i.id "
        "JOIN borrowers_live b ON c.borrower_id = b.id "
        "WHERE c.checked_in IS NULL "
        "ORDER BY c.checked_out ASC, c.id ASC",
        (get_overdue_days(db),),
    ).fetchall()
    return [{**dict(row), "overdue": bool(row["overdue"])} for row in rows]


def count_overdue(db) -> int:
    """How many checkouts are overdue — the same predicate as get_overdue_loans."""
    return db.execute(
        "SELECT COUNT(*) AS c FROM checkouts_live c "
        "JOIN items_live i ON c.item_id = i.id "
        f"WHERE {OVERDUE_CONDITION}",
        (get_overdue_days(db),),
    ).fetchone()["c"]


# --- Borrowers ---

@router.post("/borrowers")
async def create_borrower(
    request: Request,
    name: str = Form(...),
    _=Depends(require_role("admin")),
    __=Depends(require_feature("lending")),
):
    """Add a borrower by name, unlinked to any account.

    A name an unlinked borrower already holds adds nothing, and the page says so.
    A name held only by an account-linked borrower takes decision 6's suffix —
    `Vic (2)`, `Vic (3)` — so a neighbour's loan never lands on the account's
    row and shows on that person's Borrowing page (claude-m2). A linked row's
    name is compared without case, as approval's suffix compares it.
    """
    base = name.strip()
    if not base:
        return next_page.say(
            request, RedirectResponse(url="/settings", status_code=303),
            i18n.gettext("Enter a name."), refused=True)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        candidate, n = base, 1
        while True:
            held = db.execute(
                "SELECT 1 FROM borrowers_live WHERE name = ? AND user_id IS NULL",
                (candidate,),
            ).fetchone()
            if held is not None:
                break  # this name is already a plain borrower here
            linked = db.execute(
                "SELECT 1 FROM borrowers_live WHERE name = ? COLLATE NOCASE "
                "AND user_id IS NOT NULL",
                (candidate,),
            ).fetchone()
            if linked is None:
                db.execute(
                    "INSERT OR IGNORE INTO borrowers (name, household_id) VALUES (?, ?)",
                    (candidate, household.scope_id(db)),
                )
                break
            n += 1
            candidate = f"{base} ({n})"
    if held is not None:
        return next_page.say(
            request, RedirectResponse(url="/settings", status_code=303),
            i18n.gettext("That borrower is already in the list."), refused=True)
    return next_page.say(request, RedirectResponse(url="/settings", status_code=303), i18n.gettext("Borrower added"))


@router.post("/borrowers/{borrower_id}/delete")
async def delete_borrower(
    request: Request,
    borrower_id: RowId,
    _=Depends(require_role("admin")),
    __=Depends(require_feature("lending")),
):
    """Remove a borrower and, with them, their completed loan history.

    `checkouts.borrower_id` has no ON DELETE action and foreign keys are
    enforced, so deleting a borrower who has ever returned a book used to
    raise IntegrityError and 500 (issue #29). Their history goes with them,
    matching what deleting a location or a platform already does.
    """
    with get_db() as db:
        # Take the write lock *before* reading the guard. sqlite3 opens no
        # transaction for a bare SELECT, so without this the active-loan
        # count is read outside any lock and a checkout committed between
        # that read and the DELETE below would be destroyed as "history".
        # The foreign key used to make that interleaving fail safe; the
        # cascade removes that accidental protection, so the lock replaces
        # it. Read, decide, and write are now one serialized unit.
        db.execute("BEGIN IMMEDIATE")
        # Another household's borrower is not ours to delete or to count.
        if db.execute(
            "SELECT 1 FROM borrowers_live WHERE id = ?", (borrower_id,)
        ).fetchone() is None:
            return RedirectResponse(url="/settings", status_code=303)
        active = db.execute(
            "SELECT COUNT(*) as c FROM checkouts_live WHERE borrower_id = ? AND checked_in IS NULL",
            (borrower_id,),
        ).fetchone()["c"]
        if active > 0:
            return RedirectResponse(url="/settings?borrower_error=active", status_code=303)
        db.execute(
            "DELETE FROM checkouts WHERE borrower_id = ? "
            "AND id IN (SELECT id FROM checkouts_live)",
            (borrower_id,),
        )
        db.execute(
            "DELETE FROM borrowers WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (borrower_id,),
        )
    return next_page.say(request, RedirectResponse(url="/settings", status_code=303), i18n.gettext("Borrower removed"))


# --- Checkouts ---

@router.post("/items/{item_id}/checkout")
async def checkout_item(
    request: Request,
    item_id: RowId,
    borrower_id: FormInt,
    due_days: FormInt = 14,
    notes: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("lending")),
):
    """Check out an item to a borrower."""
    if due_days > 0:
        try:
            due = (date.today() + timedelta(days=due_days)).isoformat()
        except OverflowError:
            return JSONResponse(
                {"ok": False, "message": i18n.gettext("Due date is out of range")}, status_code=400
            )
    else:
        due = None

    with get_db() as db:
        # Lock first: an item trashed or lent between these reads and the
        # INSERT would otherwise get a loan anyway (G18).
        db.execute("BEGIN IMMEDIATE")
        # A stale item page can still post here after the item went to Trash.
        if db.execute("SELECT 1 FROM items_live WHERE id = ?", (item_id,)).fetchone() is None:
            return JSONResponse({"ok": False, "message": i18n.gettext("Item not found")}, status_code=404)
        # Check not already checked out
        active = db.execute(
            "SELECT id FROM checkouts_live WHERE item_id = ? AND checked_in IS NULL", (item_id,)
        ).fetchone()
        if active:
            return {"ok": False, "message": i18n.gettext("Already checked out")}
        # A loan has no household column: it belongs to its item's, so the
        # borrower must be this household's too.
        borrower = db.execute(
            "SELECT name FROM borrowers_live WHERE id = ?", (borrower_id,)
        ).fetchone()
        if borrower is None:
            return JSONResponse(
                {"ok": False, "message": i18n.gettext("Borrower not found")}, status_code=404
            )

        # The lender is whoever made the loan (D19): their own digest gets it.
        # Re-read under this lock: an account deleted since auth answers as
        # an expired session, not a foreign-key 500.
        live_user.require_live_user(db, request.state.user["id"])
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, due_date, notes, lent_by) VALUES (?, ?, ?, ?, ?)",
            (item_id, borrower_id, due, notes.strip() or None, request.state.user["id"]),
        )

    return next_page.say(
        request, RedirectResponse(url=f"/item/{item_id}", status_code=303),
        i18n.gettext("Lent to %(name)s") % {"name": borrower["name"]})


@router.post("/checkouts/{checkout_id}/checkin")
async def checkin_item(
    request: Request,
    checkout_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("lending")),
):
    """Check in an active item loan exactly once."""
    with get_db() as db:
        checkout = db.execute(
            "SELECT c.item_id, c.checked_in, b.name FROM checkouts_live c "
            "LEFT JOIN borrowers_live b ON b.id = c.borrower_id WHERE c.id = ?", (checkout_id,)
        ).fetchone()
        if not checkout:
            return JSONResponse(
                {"ok": False, "message": i18n.gettext("Checkout not found")}, status_code=404
            )
        if checkout["checked_in"] is not None:
            return JSONResponse(
                {"ok": False, "message": i18n.gettext("Checkout already checked in")}, status_code=409
            )
        cursor = db.execute(
            "UPDATE checkouts SET checked_in = datetime('now') "
            "WHERE id = ? AND checked_in IS NULL "
            "AND id IN (SELECT id FROM checkouts_live)",
            (checkout_id,),
        )
        if cursor.rowcount != 1:
            return JSONResponse(
                {"ok": False, "message": i18n.gettext("Checkout already checked in")}, status_code=409
            )
    message = i18n.gettext("Returned")
    if checkout["name"]:
        message = i18n.gettext("Returned from %(name)s") % {"name": checkout["name"]}
    return next_page.say(
        request, RedirectResponse(url=f"/item/{checkout['item_id']}", status_code=303), message)


@router.post("/checkouts/{checkout_id}/due")
async def change_due_date(
    request: Request,
    checkout_id: RowId,
    due_date: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("lending")),
):
    """A new due date for an open loan, or none. The next reminder follows it."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        checkout = db.execute(
            "SELECT item_id, checked_in FROM checkouts_live WHERE id = ?", (checkout_id,)).fetchone()
        if not checkout:
            return JSONResponse(
                {"ok": False, "message": i18n.gettext("Checkout not found")}, status_code=404
            )
        refused = True
        if checkout["checked_in"] is not None:
            message = i18n.gettext("That loan has already ended.")
        else:
            try:
                due = borrowings.parse_due(due_date)
            except borrowings.Refused:
                message = i18n.gettext("Enter a valid date.")
            else:
                db.execute("UPDATE checkouts SET due_date = ? "
                           "WHERE id = ? AND id IN (SELECT id FROM checkouts_live)", (due, checkout_id))
                message = i18n.gettext("Due back: %(date)s") % {"date": due} if due else i18n.gettext("No due date")
                refused = False
    return next_page.say(
        request, RedirectResponse(url=f"/item/{checkout['item_id']}", status_code=303), message, refused=refused)


@router.get("/checkouts/overdue")
async def overdue_items(
    request: Request,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("lending")),
):
    """List all overdue checkouts (explicit due date or fallback window)."""
    with get_db() as db:
        return get_overdue_loans(db)
