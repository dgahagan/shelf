"""The Duplicates page: probable duplicate records, merged or dismissed.

One page and two API routes over `app/services/duplicates.py`:

- `GET /duplicates` — the two lists (same identifier; same title and author),
  a third one while two magazine issues look like one, and the Dismissed section.
- `POST /api/duplicates/dismiss` — "Not duplicates" for a whole group, every
  pair in one request.
- `DELETE /api/duplicates/dismiss` — Restore one dismissed pair.

The merge itself is the existing `POST /api/items/merge`; the page's script
calls it directly. That route is admin, so these are **admin** too, unlike
their Labels and Audits siblings: an editor shown the finder would meet a
button they cannot press. Every route declares `require_role("admin")`
**then** `require_feature("collector")`, the order the registry lint checks.

The client is `fetch`, not htmx, so a refusal answers **200** with
`{"ok": false, "message": …}` — the merge route's own shape — and the script
shows the message. Both writes take `BEGIN IMMEDIATE` first (G18) and nothing
logs under it (G3).
"""

from fastapi import APIRouter, Depends, Request

from app import i18n
from app.auth import require_role
from app.config import MEDIA_TYPES
from app.database import get_db
from app.features import require_feature
from app.json_body import json_object
from app.services import duplicates, periodical_twins

page_router = APIRouter()
router = APIRouter(prefix="/api/duplicates")


@page_router.get("/duplicates")
async def duplicates_page(
    request: Request,
    _=Depends(require_role("admin")),
    __=Depends(require_feature("collector")),
):
    with get_db() as db:
        identifier, title_author, hidden = duplicates.groups(db)
        issues, hidden["issue"] = duplicates.issue_groups(db)
        dismissed = duplicates.dismissed_pairs(db)
    lists = [
        ("identifier", i18n.gettext("Same ISBN or barcode"), None, identifier),
        ("title_author", i18n.gettext("Same title and author"),
         i18n.gettext("Probably duplicates — check before merging."), title_author),
    ]
    if issues:
        lists.append(("issue", i18n.gettext("Same magazine issue"),
                      i18n.gettext("Probably one issue, entered twice — check the number and date before merging."),
                      issues))
    return request.app.state.templates.TemplateResponse(
        request, "duplicates.html", {
            "lists": lists,
            "hidden": hidden,
            "dismissed": dismissed,
            "media_types": MEDIA_TYPES,
            "field_labels": {**duplicates.FIELD_LABELS, **periodical_twins.FIELD_LABELS},
            "max_ids": duplicates.MAX_IDS,
            "max_planned": duplicates.MAX_PLANNED,
        })


async def _ids(request: Request, *, exact: int | None = None) -> list[int] | str:
    body = await json_object(request)
    if body is None:
        return i18n.gettext("Invalid request")
    return duplicates.parse_ids(body.get("item_ids"), exact=exact)


@router.post("/dismiss")
async def dismiss(
    request: Request,
    _=Depends(require_role("admin")),
    __=Depends(require_feature("collector")),
):
    ids = await _ids(request)
    if isinstance(ids, str):
        return {"ok": False, "message": ids}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        refusal = duplicates.dismiss(db, ids)
        if refusal:
            db.rollback()
            return {"ok": False, "message": refusal}
    return {"ok": True, "pairs": len(ids) * (len(ids) - 1) // 2}


@router.delete("/dismiss")
async def restore(
    request: Request,
    _=Depends(require_role("admin")),
    __=Depends(require_feature("collector")),
):
    ids = await _ids(request, exact=2)
    if isinstance(ids, str):
        return {"ok": False, "message": ids}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        duplicates.restore(db, *ids)
    return {"ok": True}
