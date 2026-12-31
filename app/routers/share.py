"""Public read-only share links. See .devdocs/archive/completed/SHARE_LINKS.md.

/share/<token> is the app's only intentionally unauthenticated page. It is
GET-only, rate-limited, marked noindex, and renders a deliberately minimal
field set — never locations, loans, valuations, notes, or ISBNs. A link may
carry an expiry, after which it answers exactly as an unknown token does.
"""
import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from app.row_ids import RowId
from app import i18n, next_page
from app import features
from app import household
from app import live_user
from app.auth import require_role
from app.config import BOOK_MEDIA_TYPES
from app.database import get_db
from app.services import covers, lists

router = APIRouter()

SCOPES = ("wishlist", "collection")
# The expiry choices: a fixed set of durations, computed server-side as a
# SQLite modifier — never a timestamp from the client (design: no date picker).
EXPIRY_CHOICES = {"": None, "7": "+7 days", "30": "+30 days", "90": "+90 days", "365": "+365 days"}
# Items per share page, not a cap on the list: every item stays reachable by
# Previous/Next. It bounds the size of each anonymous response, which is why it
# is not a setting (#209) — a setting would make that size a function of the
# collection. Read at call time, so a test may shrink it.
SHARE_PAGE_SIZE = 500


def _page_number(raw: str, pages: int) -> int:
    """The 1-based page a `?page=` value asks for, clamped into 1..pages.

    Never raises: junk, zero and negatives mean page 1, and a value past the
    end means the last page, so a page link stays live as the list shrinks.
    """
    try:
        page = int(raw.strip())
    except ValueError:  # also Python's refusal of an over-long digit string
        return 1
    return min(max(page, 1), pages)


def _not_found() -> HTMLResponse:
    """The one refusal both anonymous routes give, so their misses are the same bytes."""
    return HTMLResponse(i18n.gettext("Not found"), status_code=404,
                        headers={"X-Robots-Tag": "noindex"})


def _link(db, token: str):
    """The share link for `token`, or None — also None while Sharing is off,
    and None once the link has expired.

    With Sharing turned off, every token takes the unknown-token path: the
    same statement, so the same bytes. An anonymous visitor must not learn
    that sharing exists and is off (the design's decision f). An expired link
    takes the same path, through the same `if not link` branch in both
    routes, so a visitor cannot tell expired, revoked, unknown and sharing-off
    apart. Expiry is tested here, in the read, and never by a sweep: there is
    no window in which an expired row still serves. `expires_at` is compared
    on SQLite's clock, the same clock that wrote it.
    """
    if not features.feature_enabled("share"):
        return None
    return db.execute(
        "SELECT * FROM share_links WHERE token = ? "
        "AND (expires_at IS NULL OR expires_at > datetime('now'))",
        (token,),
    ).fetchone()


def _scope_where(link) -> str:
    """The link's scope as a WHERE fragment over `items_live i`.

    A WHERE string, not a bound parameter: "wishlist" means list membership
    (#125), which is an EXISTS subquery, while "collection" is still
    possession. Neither binds a value.
    """
    return lists.WISHLISTED_SQL if link["scope"] == "wishlist" else "i.owned = 1"


def _resolve(token: str):
    """The link for `token`, read on a connection of its own.

    The token lookup runs before any household exists: an anonymous visitor
    has none until the link names it. The page's reads then open a new
    connection inside `household_scope(link["household_id"])`, because the
    scope is fixed when a connection opens (Households 1a, decision 2).
    That connection is also opened inside `household.public_scope()`, so it
    reads `sees_private = 0` and the views hide every `private` item (row
    14d), whoever is signed in on the browser that follows the link.
    """
    with get_db() as db:
        return _link(db, token)


@router.get("/share/{token}")
async def share_page(request: Request, token: str, page: str = ""):
    templates = request.app.state.templates
    link = _resolve(token)
    if not link:
        return _not_found()
    with household.household_scope(link["household_id"]), household.public_scope(), get_db() as db:
        scope_where = _scope_where(link)
        types = dict(db.execute(
            f"SELECT media_type, COUNT(*) FROM items_live i WHERE {scope_where} GROUP BY media_type"
        ).fetchall())
        total = sum(types.values())
        size = SHARE_PAGE_SIZE
        pages = max(1, -(-total // size))
        current = _page_number(page, pages)
        # Minimal field set on purpose — see the plan doc's exposure rules.
        # `i.id` breaks title ties so a page seam never shows a row twice or
        # drops it, and names the cover in its scoped URL (SR-covers): the
        # cover route checks the id against this link's scope, so an id shows
        # nothing the page does not.
        items = db.execute(
            "SELECT i.id, title, authors, cover_path, media_type, publish_year, "
            f"series_name, series_position, series_label FROM items_live i WHERE {scope_where} "
            "ORDER BY title COLLATE NOCASE, i.id LIMIT ? OFFSET ?",
            (size, (current - 1) * size),
        ).fetchall()

    def _page_url(n: int) -> str:
        # Prefix-free; the template prepends base_path.
        base = f"/share/{link['token']}"
        return base if n == 1 else f"{base}?page={n}"

    resp = templates.TemplateResponse(
        request, "share.html",
        {"link": link, "items": items, "scope": link["scope"],
         "only_books": BOOK_MEDIA_TYPES.issuperset(types),
         "total": total, "page": current, "pages": pages,
         "prev_url": _page_url(current - 1) if current > 1 else None,
         "next_url": _page_url(current + 1) if current < pages else None},
    )
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


# GET and HEAD, as the /covers/ StaticFiles mount answered both (codex-R2).
@router.api_route("/share/{token}/cover/{item_id}", methods=["GET", "HEAD"])
async def share_cover(token: str, item_id: RowId):
    """One cover from a share page, only if the item is in this link's scope.

    Every miss — unknown token, Sharing off, out of scope, in Trash, no cover,
    a stored path `covers.cover_file` refuses, a missing file — is
    `_not_found()`, the share page's own refusal, so a visitor cannot tell
    them apart. The file comes from the row's `cover_path`, never from the URL.
    The limiter does not charge this path (main.py, RateLimitMiddleware): a
    page lazily loads up to SHARE_PAGE_SIZE covers, and the token is the
    defence.
    """
    link = _resolve(token)
    if not link:
        return _not_found()
    with household.household_scope(link["household_id"]), household.public_scope(), get_db() as db:
        row = db.execute(
            f"SELECT cover_path FROM items_live i WHERE i.id = ? AND ({_scope_where(link)})",
            (item_id,),
        ).fetchone()
    path = covers.cover_file(row["cover_path"]) if row and row["cover_path"] else None
    if path is None:
        return _not_found()
    return FileResponse(
        path, media_type="image/jpeg",
        headers={"X-Robots-Tag": "noindex", "Cache-Control": "private, no-cache"},
    )


@router.post("/api/share")
async def create_share_link(
    request: Request,
    scope: str = Form("wishlist"),
    label: str = Form(""),
    expires_in: str = Form(""),
    user=Depends(require_role("admin")),
    __=Depends(features.require_feature("share")),
):
    if scope not in SCOPES:
        return JSONResponse(
            {"ok": False, "message": i18n.gettext("Invalid share scope")}, status_code=400
        )
    if expires_in not in EXPIRY_CHOICES:
        return JSONResponse(
            {"ok": False, "message": i18n.gettext("Invalid share expiry")}, status_code=400
        )
    modifier = EXPIRY_CHOICES[expires_in]
    token = secrets.token_urlsafe(16)
    with get_db() as db:
        # The INSERT names the caller (created_by): re-read them under the
        # write lock the helper takes, so a deleted account answers as an
        # expired session rather than a foreign-key 500.
        live_user.require_live_user(db, user["id"])
        params = (token, scope, label.strip()[:100] or None, household.scope_id(db), user["id"])
        if modifier is None:
            # Never expires: NULL bound directly, not datetime('now', NULL).
            db.execute(
                "INSERT INTO share_links (token, scope, label, household_id, created_by, "
                "expires_at) VALUES (?, ?, ?, ?, ?, NULL)",
                params,
            )
        else:
            db.execute(
                "INSERT INTO share_links (token, scope, label, household_id, created_by, "
                "expires_at) VALUES (?, ?, ?, ?, ?, datetime('now', ?))",
                params + (modifier,),
            )
    return next_page.say(request, RedirectResponse(url="/settings", status_code=303), i18n.gettext("Share link created"))


@router.post("/api/share/{link_id}/delete")
async def revoke_share_link(request: Request, link_id: RowId, _=Depends(require_role("admin")),
                            __=Depends(features.require_feature("share"))):
    with get_db() as db:
        cursor = db.execute(
            "DELETE FROM share_links WHERE id = ? AND household_id = " + household.SCOPE_SQL,
            (link_id,),
        )
        if cursor.rowcount != 1:
            return JSONResponse(
                {"ok": False, "message": i18n.gettext("Share link not found")}, status_code=404
            )
    return next_page.say(request, RedirectResponse(url="/settings", status_code=303), i18n.gettext("Share link revoked"))
