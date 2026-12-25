"""The feature guide: three questions, a preview of the switches they suggest,
and one first task once they are saved.

Feature flags belong to the server, so every route here is the server admin's.
The questions are a plain GET form: an answer lives in the address and nowhere
else, and neither asking nor previewing writes anything. Only the POST does.

`app/services/setup_guide.py` holds the tables and decides; this module adds
what only the database knows, which is the switches in use and the keys saved.
"""

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from app import features
from app.auth import require_server_admin
from app.config import MEDIA_TYPES
from app.database import get_db, get_setting
from app.i18n import N_, gettext
from app.services import setup_guide, update_check

router = APIRouter(dependencies=[Depends(require_server_admin())])

#: Question 3: value -> (label, what choosing it does).
DETAIL_TEXT: dict[str, tuple[str, str]] = {
    "simple": (
        N_("Only what I picked"),
        N_("Turns on what your answers above need, and nothing else."),
    ),
    "everyday": (
        N_("The everyday extras too"),
        N_("Adds what the Standard profile turns on, such as Lending, Series and Statistics. Leaves out what is for things you do not own."),
    ),
    "all": (
        N_("Everything that fits what I own"),
        N_("Adds every other feature too, including ones that need a key or your own server. Leaves out what is for things you do not own."),
    ),
}

#: `Recommendation.reason` -> the words for it. Only "task" uses `task`.
REASON_TEXT: dict[str, str] = {
    "task": N_("You picked: %(task)s"),
    "media": N_("For what you own"),
    "everyday": N_("An everyday extra"),
    "fits": N_("Fits what you own"),
    "none": N_("Not needed for what you picked"),
}

#: `Feature.needs` -> the short word for it.
NEED_WORDS: dict[str, str] = {
    "": N_("Works now"),
    "free": N_("Free to set up"),
    "server": N_("Needs your own server"),
    "paid": N_("May cost money"),
}

_ALERTS_GO_TO = N_("Alerts go to a notification URL. Each owner or member can set one on their Account page.")

#: What a saved key does not settle, so these show whether or not it is saved.
NOTES: dict[str, tuple[str, ...]] = {
    "price_alerts": (_ALERTS_GO_TO,),
    "release_radar": (N_("Also needs Hardcover on, and Series to add watches."), _ALERTS_GO_TO),
}

#: The loan probe counts the active library only, but the reminders stop in
#: all of them, so this shows even when the probe finds nothing.
LOSSES: dict[str, str] = {
    "lending": N_("Turning off Lending pauses overdue reminders in every library."),
}


def _ready_keys(rows: list[dict]) -> set[str]:
    """The features in `features.feature_rows()` that need nothing more.

    By field, not by feature: Valuation has no check of its own, but it uses
    the key that Price alerts checks.
    """
    ready_fields = {r["setup_field"] for r in rows if r["configured"]}
    return {r["key"] for r in rows if not r["needs"] or r["setup_field"] in ready_fields}


def _preview_rows(recommended: list[setup_guide.Recommendation], rows: list[dict]) -> list[dict]:
    """`features.feature_rows()` with the suggestion and the words for it."""
    ready_keys = _ready_keys(rows)
    suggested = {r.key: r for r in recommended}
    out = []
    for row in rows:
        rec = suggested[row["key"]]
        ready = row["key"] in ready_keys
        out.append({
            **row,
            "on": rec.on,
            "reason_text": REASON_TEXT[rec.reason],
            "task": rec.task,
            "ready": ready,
            "need_word": NEED_WORDS["" if ready else row["needs"]],
            "notes": NOTES.get(row["key"], ()),
            "loss": LOSSES.get(row["key"], "") if row["enabled"] else "",
        })
    return out


def _unsaved_keys(own: list[str], enabled: set[str]) -> list[setup_guide.OptionalKey]:
    """The optional keys for `own` that are not saved yet. Read one by one with
    `get_setting`, so a key set only in the environment counts as saved."""
    with get_db() as db:
        return [k for k in setup_guide.optional_keys(own, enabled)
                if not all((get_setting(db, s) or "").strip() for s in k.settings)]


def _to_connect(rows: list[dict]) -> list[dict]:
    """What the features that are on still need, one entry per setup field:
    Hardcover and Release radar wait for the same token."""
    ready_keys = _ready_keys(rows)
    by_field: dict[tuple[str, str], dict] = {}
    for row in rows:
        if not row["enabled"] or row["key"] in ready_keys:
            continue
        entry = by_field.setdefault(row["setup_field"], {
            "names": [],
            "text": row["needs_text"],
            "setup_field": row["setup_field"],
        })
        # A subscript inside gettext() would be extracted as the string "label".
        label = row["label"]
        entry["names"].append(gettext(label))
    return list(by_field.values())


@router.get("/settings/guide")
async def guide(
    request: Request,
    go: str = "",
    own: list[str] = Query([]),
    want: list[str] = Query([]),
    detail: str = "",
):
    """The questions, and the preview once they are answered.

    Any address answers 200: an unknown value is ignored. Opened without
    answers, the form describes the switches in use.
    """
    # One read of the switches for the whole page, so the form, the markers
    # and the count agree. It opens its own connections.
    rows = features.feature_rows()
    answered = bool(go.strip())
    if answered:
        own, want = setup_guide.clean_own(own), setup_guide.clean_want(want)
        detail = setup_guide.clean_detail(detail)
    else:
        own, want, detail = setup_guide.starting_answers(r["key"] for r in rows if r["enabled"])
    context = {
        "media_groups": setup_guide.MEDIA_GROUPS,
        "media_types": MEDIA_TYPES,
        "tasks": setup_guide.TASKS,
        "details": DETAIL_TEXT,
        "own": own,
        "want": want,
        "detail": detail,
        "answered": answered,
    }
    if answered:
        preview = _preview_rows(setup_guide.recommend(own, want, detail), rows)
        context["preview_rows"] = preview
        context["change_count"] = sum(r["on"] != r["enabled"] for r in preview)
        with get_db() as db:
            context["updates_on"] = update_check.is_on(db)
        context["optional_keys"] = _unsaved_keys(own, {r["key"] for r in preview if r["on"]})
    return request.app.state.templates.TemplateResponse(request, "setup_guide.html", context)


@router.post("/settings/guide")
async def save_guide(
    shown: list[str] = Form([]),
    on: list[str] = Form([]),
    own: list[str] = Form([]),
    updates: str = Form(""),
    updates_was: str = Form(""),
):
    """Save the preview's boxes. `shown` names every row the page had and `on`
    the ticked ones, so a page left open across an upgrade cannot turn off a
    feature it never showed. Every box clear is a valid choice.

    `updates_was` is the update check as the page drew it. Only a box that
    differs from it is saved, so an old page cannot undo another admin's change.
    """
    shown_keys, on_keys = set(shown), set(on)
    if not shown_keys or not shown_keys <= features.FEATURES.keys() or not on_keys <= shown_keys:
        raise HTTPException(status_code=400)
    with get_db() as db:
        for key in features.FEATURES:
            if key in shown_keys:
                features.set_feature_enabled(db, key, key in on_keys)
        updates_on = updates == "1"
        if updates_was in ("0", "1") and updates_on != (updates_was == "1"):
            update_check.set_enabled(db, updates_on)
    query = urlencode([("own", media_type) for media_type in setup_guide.clean_own(own)])
    return RedirectResponse(url="/settings/guide/done" + (f"?{query}" if query else ""), status_code=303)


@router.get("/settings/guide/done")
async def guide_done(request: Request, own: list[str] = Query([])):
    """Where saving lands: what is on now, and one thing to do first. It reads
    the switches as they are, so opening it by hand is harmless."""
    rows = features.feature_rows()
    enabled = {r["key"] for r in rows if r["enabled"]}
    off_labels = [r["label"] for r in rows if r["key"] in ("series", "hardcover") and not r["enabled"]]
    return request.app.state.templates.TemplateResponse(request, "setup_guide_done.html", {
        "on_count": len(enabled),
        "radar_waits_for": [gettext(label) for label in off_labels] if "release_radar" in enabled else [],
        "to_connect": _to_connect(rows),
        "optional_keys": _unsaved_keys(setup_guide.clean_own(own), enabled),
    })
