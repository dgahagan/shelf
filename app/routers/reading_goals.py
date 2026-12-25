"""Set, change and clear the yearly reading goal from the Stats card, and
choose whether books read together count.

Both routes answer `fragments/reading_goal.html`, rooted at
`#reading-goal`. It is open to a viewer: the goal is the reader's own, as a
rating is.

Every refusal here answers 200 with the sentence in the card, because htmx
swaps no 4xx body (G145), and writes nothing. The fields are plain strings
for the same reason: a typed parameter would answer bad input with a 422.

The form carries the library and the year its card was drawn for. Every tab
shares one active library, and a tab can stay open over New Year, so either
may have changed by the time the form is sent. The library is checked first,
under the lock: it must be this library, and the reader still a member of it.
The card that says the year changed offers a form, and that form must not be
for a library the reader did not choose here, or was removed from.
"""
import json
from datetime import date

from fastapi import APIRouter, Depends, Form, Request

from app import household, i18n, live_user
from app.auth import require_role
from app.database import get_db
from app.features import require_feature
from app.routers import items_common
from app.services import membership, reading_goals, shared_reads

router = APIRouter()


def _today() -> date:
    """The date this module reads: one seam, so a test can pin the year."""
    return date.today()


@router.post("/api/stats/reading-goal")
async def save_reading_goal(request: Request,
                            household_id: str = Form(""), year: str = Form(""),
                            goal: str = Form(""), clear: str = Form(""),
                            _=Depends(require_role("viewer")),
                            __=Depends(require_feature("stats"))):
    """Save the goal, or delete it when `clear` is set."""
    ctx: dict = {"reading_goal": None}
    toast = None
    with get_db() as db:
        # The lock first, then the reader re-checked under it (G18, G209).
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, household.scope_user(db))
        # Read after the lock: the wait for it can cross New Year.
        this_year = _today().year
        if membership.is_current_member_library(db, household_id):
            if year != str(this_year):
                ctx["goal_notice"] = i18n.gettext(
                    "The year has changed, so nothing was saved. Set your goal for %(year)s."
                ) % {"year": this_year}
            elif clear:
                reading_goals.clear(db, this_year)
                toast = i18n.gettext("Goal cleared")
            elif (number := reading_goals.parse(goal)) is None:
                ctx["goal_error"] = i18n.gettext("Enter a whole number from 1 to 9999")
                ctx["goal_typed"] = goal
            else:
                reading_goals.save(db, this_year, number)
                toast = i18n.gettext("Goal saved")
            ctx["reading_goal"] = reading_goals.card(db, this_year)
            # A card with no goal has no Clear button to give focus back to (G188).
            ctx["focus_goal_input"] = bool(clear) and ctx["reading_goal"]["goal"] is None
    # Rendered after the block: the template wrapper can log, and a log inside
    # the write transaction would wait on this route's own lock (G3).
    resp = request.app.state.templates.TemplateResponse(request, "fragments/reading_goal.html", ctx)
    if toast:
        resp.headers["HX-Trigger"] = items_common._toast_header(toast)
    return resp


@router.post("/api/stats/count-shared-reads")
async def save_count_shared_reads(request: Request,
                                  household_id: str = Form(""), count: str = Form(""),
                                  _=Depends(require_role("viewer")),
                                  __=Depends(require_feature("stats"))):
    """Store whether shared reads count for the reader. An unticked box posts
    nothing, which means no.

    The choice is one per person, but the card it sits on is per library, so a
    card drawn for another library writes nothing (G226).
    """
    ctx: dict = {"reading_goal": None}
    saved = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, household.scope_user(db))
        if membership.is_current_member_library(db, household_id):
            shared_reads.set_counts(db, bool(count))
            saved = True
            ctx["reading_goal"] = reading_goals.card(db, _today().year)
    # Rendered after the block, as above (G3).
    resp = request.app.state.templates.TemplateResponse(request, "fragments/reading_goal.html", ctx)
    if saved:
        # A reload: the year's bar and the "Finished in" tile change with the
        # goal (G228). On `body`, so the card's swap cannot swallow the event.
        resp.headers["HX-Trigger"] = json.dumps({"shelfReloadWithToast": {
            "target": "body", "message": i18n.gettext("Setting saved"), "type": "success",
            "focus": "reading-goal-shared"}})
    return resp
