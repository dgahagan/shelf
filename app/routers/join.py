"""Invite links: `GET` and `POST /join/{token}` (Households 2a, design §4).

The first route that creates an account without a session, so its middleware
arithmetic is part of its contract (`app/main.py`, `app/body_limit.py`):

- **Auth is skipped** (`/join/` is in `_SKIP_AUTH_PREFIXES`), so this module
  resolves the optional session itself with `auth.identify`, the resolver
  `AuthMiddleware` uses: through the trusted proxy the header decides and the
  cookie is never read. The skip also
  skips three things the middleware would otherwise do (G68), each decided
  here: the zero-user `/setup` redirect (with no users, every token is the
  invalid page: an invite must never create the first account, which would
  leave a server with no administrator); the no-membership page (a signed-in
  user with no library is exactly who an invite is for); and the sliding
  session refresh (the 303 to `/` refreshes on the next request).
- **A cookie-less cross-site `GET`** is bounced once by `AuthMiddleware`
  before the skip, so a signed-in user who clicks the link in webmail (the
  session cookie is SameSite=Strict) arrives with the cookie and sees Accept.
- **The CSRF token check is skipped** (`_SKIP_CSRF_PREFIXES`); the
  fetch-metadata gate still refuses a cross-site `POST` before the route.
- **Rate limit:** `GET` on the per-IP bucket; `POST` on the per-network
  sign-in bucket it shares with `/login` and `/setup`. A `POST` over that
  limit reaches the route flagged (`auth_routes.rate_limited`), which then
  renders the page `GET` would show, at 429 with `Retry-After`: the signup
  and Accept forms carry the wait, the other states do not (waiting changes
  nothing). It does no bcrypt and takes no write lock. The middleware's
  guard turns any other answer, such as the proxy refusal's 403, into its
  plain 429.
- **Body ceiling:** a `POST` takes `AUTH_FORM_CEILING`.
- **Through the trusted proxy** (proxy sign-in on, `auth.from_proxy_peer`),
  no account is ever created here: a header-signed-in user accepts as usual,
  and anyone else (no header, a malformed one, or one naming someone who may
  not sign in by it) is refused on `GET` and `POST` by `_proxy_refusal`,
  before the form is shown or its fields used. The invite stays unspent.

Every invalid answer is one page with one body, HTTP 404, on `GET` and `POST`
(decision D8): unknown, used, expired, revoked, over-length, and any token on
a server with no users. Every response carries `Cache-Control: no-store` and
`X-Robots-Tag: noindex`. All copy lives in `join.html` (G58); this module
passes state.

Writes run under `BEGIN IMMEDIATE` as the block's first statement (G18), and
the account, the consumption and the membership commit together (G118).
bcrypt runs before the transaction opens. Nothing logs inside it (G3), and
nothing ever logs the token.
"""

import logging
import sqlite3

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app import auth, i18n, next_page, proxy_trust
from app.auth import (
    PASSWORD_MIN,
    create_token,
    get_user_count,
    hash_password,
    set_auth_cookie,
    set_library_cookie,
)
from app.database import get_db
from app.household import MEMBER_TO_GATE
from app.routers.auth_routes import _log_name, proxy_handled_page, rate_limited
from app.services import invites, membership

logger = logging.getLogger(__name__)

router = APIRouter()

_HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}


def _render(request: Request, state: str, *, status: int = 200, invite: dict | None = None,
            viewer: dict | None = None, error: str | None = None, username: str = "",
            display_name: str = "", retry_after: int | None = None):
    """The join page in one of its states: invalid, signup, accept, already.

    With `retry_after` (a sign-in over its limit) the page answers 429 with
    `Retry-After`, and the two states with a form show the wait (R10).
    """
    if retry_after:
        status = 429
        if state in ("signup", "accept"):
            error = "rate_limited"
    context = {"state": state, "error": error, "username": username, "display_name": display_name,
               "retry_after": retry_after}
    if state != "invalid":
        context["invite"] = invite
        context["viewer"] = viewer
    resp = request.app.state.templates.TemplateResponse(request, "join.html", context, status_code=status)
    resp.headers.update(_HEADERS)
    if retry_after:
        resp.headers["Retry-After"] = str(retry_after)
    return resp


def _invalid(request: Request, retry_after: int | None = None):
    # The context names nothing request- or token-specific, so every invalid
    # answer renders the same bytes (D8).
    return _render(request, "invalid", status=404, retry_after=retry_after)


def _redirect_home():
    resp = RedirectResponse(url="/", status_code=303)
    resp.headers.update(_HEADERS)
    return resp


def _peek(token: str) -> dict | None:
    with get_db() as db:
        return invites.peek(db, token)


def _session(request: Request) -> "auth.Identity":
    """Who the request is (`auth.identify`), with the user's saved language
    applied. A refused proxy header is anonymous here (`identity.user` None)."""
    identity = auth.identify(request)
    user = identity.user
    if user and i18n.enabled() and user.get("language"):
        i18n.current_locale.set(i18n.resolve(user["language"], request.headers.get("accept-language")))
    return identity


def _proxy_refusal(request: Request, identity: "auth.Identity"):
    """The answer through the trusted proxy to anyone not signed in by its
    header: never the signup form, never a signup (D11, most restrictive).

    A refused header gets the notice page; no header gets the "Sign-in is
    handled by your proxy" page (the login template, no form). Both are 403.
    """
    proxy_trust.report_refusal(request, identity, _log_name)
    if identity.refusal:
        # The same notice page the middleware shows (T8); /join/ skips Auth,
        # so no user is on the request state.
        request.state.user = None
        resp = request.app.state.templates.TemplateResponse(
            request, "proxy_notice.html",
            {"kind": identity.refusal, "name": identity.name}, status_code=403)
        resp.headers.update(_HEADERS)
        return resp
    # No header (or an unusable one): the proxy-handled login page, 403 on
    # GET and POST alike. The invite stays unspent.
    request.state.user = None
    resp = proxy_handled_page(request, 403)
    resp.headers.update(_HEADERS)
    return resp


def _already(invite: dict, user: dict) -> bool:
    return any(h["id"] == invite["household_id"] for h in user.get("households") or ())


def _page(request: Request, token: str, *, retry_after: int | None = None,
          username: str = "", display_name: str = ""):
    """The page for this token and viewer, chosen once for `GET` and for a
    rate-limited `POST`: reads only, no bcrypt, no write lock."""
    if get_user_count() == 0:
        return _invalid(request, retry_after)
    invite = _peek(token)
    if invite is None:
        return _invalid(request, retry_after)
    identity = _session(request)
    user = identity.user
    if user is None:
        if identity.proxy_peer:
            return _proxy_refusal(request, identity)
        return _render(request, "signup", invite=invite, retry_after=retry_after,
                       username=username, display_name=display_name)
    if _already(invite, user):
        return _render(request, "already", invite=invite, viewer=user, retry_after=retry_after)
    return _render(request, "accept", invite=invite, viewer=user, retry_after=retry_after)


@router.get("/join/{token}")
async def join_page(token: str, request: Request):
    return _page(request, token)


@router.post("/join/{token}")
async def join(
    token: str,
    request: Request,
    username: str = Form(""),
    display_name: str = Form(""),
    password: str = Form(""),
    password_confirm: str = Form(""),
):
    wait = rate_limited(request)
    if wait:
        # First: the page GET shows, with the wait; the fields are kept, never used.
        username = username.strip()
        return _page(request, token, retry_after=wait, username=username,
                     display_name=display_name.strip() or username)
    if get_user_count() == 0:
        return _invalid(request)
    # Peek first: an invalid token costs no bcrypt and no write lock.
    invite = _peek(token)
    if invite is None:
        return _invalid(request)
    identity = _session(request)
    user = identity.user
    if user is not None:
        return _accept(request, token, invite, user)
    if identity.proxy_peer:
        return _proxy_refusal(request, identity)
    return await _signup(request, token, invite, username, display_name, password, password_confirm)


def _accept(request: Request, token: str, invite: dict, user: dict):
    outcome = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            joined = invites.consume(db, token, user["id"])
        except invites.Invalid:
            outcome = "invalid"
        except membership.AlreadyMember:
            outcome = "already"
    if outcome == "invalid":
        return _invalid(request)
    if outcome == "already":
        return _render(request, "already", invite=invite, viewer=user)
    logger.info("User %s joined library %s by invite", _log_name(user["username"]), joined["household_id"])
    resp = _redirect_home()
    set_library_cookie(request, resp, joined["household_id"])
    next_page.forget(request, resp)
    return resp


async def _signup(request, token, invite, username, display_name, password, password_confirm):
    username = username.strip()
    display_name = display_name.strip() or username

    def form(error):
        return _render(request, "signup", invite=invite, error=error,
                       username=username, display_name=display_name)

    if not username or len(username) < 2:
        return form("username_short")
    if len(password) < PASSWORD_MIN:
        return form("password_short")
    if password != password_confirm:
        return form("password_mismatch")

    # bcrypt never runs while a write transaction is open.
    hashed = await run_in_threadpool(hash_password, password)
    taken = False
    try:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                cur = db.execute(
                    "INSERT INTO users (username, password, display_name, role, is_server_admin) "
                    "VALUES (?, ?, ?, ?, 0)",
                    (username, hashed, display_name, MEMBER_TO_GATE[invite["role"]]),
                )
            except sqlite3.IntegrityError:
                # Nothing was written; the invite stays unspent.
                db.rollback()
                taken = True
            if not taken:
                # Raises Invalid when a rival spent the link since the peek;
                # the exception rolls the new account back with it (G118).
                joined = invites.consume(db, token, cur.lastrowid)
                row = db.execute(
                    "SELECT id, username, role, display_name, token_version FROM users WHERE id = ?",
                    (cur.lastrowid,),
                ).fetchone()
    except invites.Invalid:
        return _invalid(request)
    if taken:
        return form("username_taken")

    logger.info("User %s signed up by invite to library %s", _log_name(username), joined["household_id"])
    # The row's token_version, never the default (G10).
    session = create_token(row["id"], row["username"], row["role"], row["display_name"], row["token_version"])
    resp = _redirect_home()
    set_auth_cookie(request, resp, session)
    set_library_cookie(request, resp, joined["household_id"])
    next_page.forget(request, resp)
    return resp
