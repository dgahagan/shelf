import asyncio
import hashlib
import ipaddress
import json
import logging
import math
import os
import re
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import Depends, FastAPI

# Configure logging for the app
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# httpx logs every outbound request URL at INFO — the whole URL, so a filter
# can blank a credential-named query value but cannot save a secret carried in
# the path. ntfy and Discord webhooks put theirs there, which made this line
# print what `notify._target` had just gone to the trouble of withholding.
# httpx has exactly two log call sites (`_client.py`, both `logger.info`) and
# emits nothing at warning or error, so raising its level drops that line and
# nothing else. The filter stays as defence in depth: it strips userinfo and
# blanks credential query values on anything httpx does still emit.
from app.log_handler import (
    HealthProbeAccessFilter,
    RedactQueryFilter,
    SQLiteHandler,
    TokenPathAccessFilter,
    quiet_http_errors,
)
quiet_http_errors()
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpx").addFilter(RedactQueryFilter())

# Docker probes /health every interval; drop the 2xx access lines (a 503 still logs).
logging.getLogger("uvicorn.access").addFilter(HealthProbeAccessFilter())
logging.getLogger("uvicorn.access").addFilter(TokenPathAccessFilter())

logger = logging.getLogger(__name__)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response, RedirectResponse

from app import browse_columns, browse_filters, household, i18n
from app import config as app_config
from app.base_path import BasePathHeadersMiddleware
from app.body_limit import BodyLimitMiddleware
from app import proxy_trust, sign_in_return, version
from app.proxy_trust import PeerCapture
from app.routers.auth_routes import _log_name
from app.config import (
    COVERS_DIR,
    CREATOR_LABELS,
    browse_creator_label,
    cover_shape,
    creator_label,
    publisher_label,
    PUBLISHER_LABELS,
    get_client_ip,
    status_labels,
)
from app.currency import CURRENCIES, format_money, get_currency
from app.services import digitization as digitization_values
from app.services import disc_format, series_number
from app.features import feature_enabled
from app.nav import nav_row
from app.services.national import (
    SEARCH_LANGS,
    book_lang_name,
    book_lang_options,
    BOOK_LANGS,
)
from app.services import audnexus
from app.services import backup_tmp
from app.services import borrow_notify
from app.services import rating
from app.services import release_notes
from app.services.retry_wait import Backoffs
from app.services import update_check
from app.services.browse_counts import source_label
from app.database import init_db, get_db
from app.routers import pages, items, items_browse, items_common, item_contents, item_copies, copy_departures, items_covers, items_covers_bulk, cover_review, cover_review_actions, items_csv, items_catalog, items_rating, items_reads, journal, reading_goals, up_next, saved_searches, items_board_games, items_music_scan, scan_copy, locations, location_order, location_page, platforms, settings, sync, checkouts, borrow_requests, borrowings, valuation, hardcover, store, series, series_tags, share, tags, intake, archive, shelf_fill, fill_sessions, romm, komga, kavita, periodicals, music, related_media, trash, labels, audits, duplicates, upcoming, api_v1, api_v1_write, libraries, join, sharing, account, account_abs, gifts, digitization, setup_guide, version_page, readers, notices, trip, scan_check
from app.routers import auth_routes
# Aliased: `api_tokens` inside the middlewares is the service module.
from app.routers import api_tokens as api_token_routes

# Add SQLite handler so logs are viewable in the web UI.
# Keep this below the app imports: a warning logged during one (app.config, for
# an invalid setting) would be written to the database before init_db() has
# checked that this release may open it.
_db_handler = SQLiteHandler()
_db_handler.setLevel(logging.INFO)
_db_handler.setFormatter(logging.Formatter("%(message)s"))
logging.getLogger("app").addHandler(_db_handler)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        # No v1 error is worth keeping, whichever stage refused.
        if response.status_code >= 400 and _is_v1(request.url.path):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # Browsers ignore HSTS over http://, and behind a trusted TLS proxy the scheme is already https.
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        # Scripts come only from Shelf itself: no inline scripts, no CDN hosts and
        # no eval. All JS is served from /static and Alpine is the CSP build (no
        # new Function). Inline styles are allowed —
        # see .devdocs/archive/completed/CSP_BUNDLING.md and .devdocs/archive/completed/ALPINE_CSP.md.
        # scripts/check_alpine_csp.py keeps template expressions parseable.
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob: https:; "  # blob: for the intake photo preview
            "connect-src 'self'; "  # PWA sync queue + SSE are same-origin only
            "font-src 'self' data:; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none';"
        )
        # Camera stays first-party for barcode scanning (html5-qrcode / ZXing
        # getUserMedia) and the photo-intake webcam viewfinder; everything else
        # is denied outright.
        response.headers["Permissions-Policy"] = (
            "camera=(self), microphone=(), geolocation=(), payment=(), usb=()"
        )
        return response


_SKIP_AUTH_PATHS = frozenset({"/login", "/setup", "/logout", "/health", "/sw.js"})
# Two lists, two decisions — edit one and the other does not move with it.
# Auth skips the vendored assets, the public share pages and the invite links
# (app/routers/join.py resolves its optional session itself). /covers/ is not
# here: covers need a session of any role (SR-covers), and a share page's
# covers come through /share/{token}/cover/{id}, scoped to its link.
_SKIP_AUTH_PREFIXES = (
    "/static/",
    "/share/",
    "/join/",
)
# CSRF's token check skips the same three. Nothing under /covers/ mutates
# (StaticFiles answers a POST with 405), so it needs no exemption here either.
# A /join/ POST is still refused cross-site by the fetch-metadata gate, as
# /login is: the invite token in the URL is its authority, not a cookie.
_SKIP_CSRF_PREFIXES = (
    "/static/",
    "/share/",
    "/join/",
)


def _cross_site_bounce(request: Request) -> Response | None:
    """Re-request a cross-site page navigation once from the same origin.

    The session cookie is SameSite=Strict, so a browser withholds it on any
    navigation that starts on another site (a dashboard, a chat link). A
    same-origin `Refresh` makes the browser ask again with the cookie (#149).
    Never on /api/: the CSRF stage refuses a foreign /api/ request of every
    method (its GET event streams do real work), so a bounce there would only
    re-request something that is refused anyway.
    """
    if request.method != "GET":
        return None
    if request.headers.get("sec-fetch-mode") != "navigate":
        return None
    if request.headers.get("sec-fetch-site") != "cross-site":
        return None
    path = request.url.path
    if path == "/api" or path.startswith("/api/"):
        return None
    # The raw path keeps its percent-encoding, so a decoded CR LF cannot reach
    # the header. A leading run of / and \ collapses to one /, so the target
    # can never be protocol-relative (//evil.example).
    raw = request.scope.get("raw_path")
    raw = raw.decode("latin-1") if raw else path
    target = "/" + raw.lstrip("/\\")
    query = request.scope.get("query_string", b"")
    if query:
        target += "?" + query.decode("latin-1")
    # A page with a type: without one, a browser on an iPad offers it as a
    # download and never follows the Refresh (#366).
    return HTMLResponse(
        "<!doctype html><title>Shelf</title>",
        headers={"Refresh": f"0;url={target}", "Cache-Control": "no-store"},
    )

# Methods that mutate state and must carry a CSRF token
_CSRF_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_DEFAULT_PORTS = {"https": 443, "http": 80}


def _foreign_request(request: Request) -> bool:
    """Did a page other than Shelf's own origin start this request?

    `Sec-Fetch-Site` is set by the browser and cannot be forged by a page, so
    it decides when present. Without it (an older browser, or plain HTTP, where
    browsers omit fetch metadata) `Origin` host:port must equal `Host`; the
    scheme is ignored because a TLS-terminating proxy changes it. With neither
    header the request is a script or test client and keeps the token check.
    Reads no cookie (G163).
    """
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site not in ("same-origin", "none")
    origin = request.headers.get("origin")
    if origin is None:
        return False
    if origin == "null":
        return True
    try:
        o = urlsplit(origin)
        h = urlsplit("//" + request.headers.get("host", ""))
        default = _DEFAULT_PORTS.get(o.scheme)
        o_port, h_port = o.port or default, h.port or default
    except ValueError:
        return True
    if not o.hostname or not h.hostname or o_port is None:
        return True
    return (o.hostname.lower(), o_port) != (h.hostname.lower(), h_port)


class CSRFMiddleware(BaseHTTPMiddleware):
    """Fetch-metadata gate, then double-submit cookie CSRF protection.

    First, a request another site or port started (`_foreign_request`) is
    refused when it mutates (any path, /login, /setup and /logout included)
    or targets /api/ (any method: the GET event streams do real work).
    Then HTMX sends the X-CSRF-Token header (configured in base.html), and
    standard browser form submissions are blocked unless the hidden _csrf
    field or header matches the csrf_token cookie.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path

        gated = request.method in _CSRF_METHODS or path == "/api" or path.startswith("/api/")
        if gated and _foreign_request(request):
            return _csrf_refused(path, "Cross-site request refused")

        # Only validate state-mutating methods on authenticated paths
        if request.method not in _CSRF_METHODS:
            return await call_next(request)
        if path in _SKIP_AUTH_PATHS or path.startswith(_SKIP_CSRF_PREFIXES):
            return await call_next(request)
        # A bearer on /api/v1 carries no ambient credential to forge:
        # AuthMiddleware already decided by it and ignored every cookie.
        if _is_v1(path) and request.headers.get("authorization") is not None:
            return await call_next(request)

        from app.auth import read_cookie
        cookie_token = read_cookie(request, "csrf_token")
        if not cookie_token:
            return _csrf_refused(path, "CSRF token missing")

        # Accept token from header (HTMX) or form field (plain HTML forms).
        # IMPORTANT: for form bodies we must cache the raw bytes BEFORE calling
        # call_next, because BaseHTTPMiddleware's receive stream is consumed once.
        # We replay the body via a patched Request so the route handler can still
        # read the form data normally.
        submitted = request.headers.get("X-CSRF-Token")
        body_bytes: bytes | None = None
        if not submitted:
            content_type = request.headers.get("content-type", "")
            if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
                body_bytes = await request.body()  # caches in request._body
                form = await request.form()
                submitted = form.get("_csrf")

        if not submitted or submitted != cookie_token:
            return _csrf_refused(path, "CSRF validation failed")

        # If we consumed the body, replay it so the route handler can read it too
        if body_bytes is not None:
            async def _replay_receive():
                return {"type": "http.request", "body": body_bytes, "more_body": False}

            patched = Request(request.scope, _replay_receive)
            return await call_next(patched)

        return await call_next(request)


def _is_v1(path: str) -> bool:
    return path == "/api/v1" or path.startswith("/api/v1/")


def _csrf_refused(path: str, message: str) -> Response:
    """The CSRF stage's 403: plain text for a page, the v1 error shape for a program."""
    if _is_v1(path):
        return JSONResponse({"error": "forbidden", "ok": False, "message": message}, status_code=403)
    return PlainTextResponse(message, status_code=403)


def _v1_unauthorized(message: str) -> JSONResponse:
    return JSONResponse(
        {"error": "unauthorized", "ok": False, "message": message},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
    )


def _v1_write_refused(can_write: bool) -> JSONResponse:
    """A good token that may not do this: 403, so an app does not drop it as revoked."""
    why = ("Only GET, HEAD and POST are accepted with a bearer token" if can_write else  # i18n: ok — API error for programs
           "This token may not make changes: it was made without Allow changes, "  # i18n: ok — API error for programs
           "or its owner may no longer edit this library")  # i18n: ok — API error for programs
    return JSONResponse({"error": "forbidden", "ok": False, "message": why}, status_code=403)


def _set_request_state(request: Request, *, user: dict | None, auth_via: str | None, identity=None) -> None:
    """The only writer of what `AuthMiddleware` records on a request.

    The cookie, the proxy and the bearer path all call it, so code that a page
    and `/api/v1` share finds every value on each of them. Add a new one here.

    `auth_via` is `"cookie"`, `"proxy"`, `"bearer"` or None. `identity` is the
    resolver's answer, None under `/api/v1`, where it does not run. `reading_as`
    is the managed reader this request reads as, `{"id", "name"}`: None here,
    and set afterwards only by the reading-as cookie, which a bearer ignores.
    """
    request.state.user = user
    request.state.auth_via = auth_via
    request.state.proxy_peer = bool(identity and identity.proxy_peer)
    request.state.identity = identity
    request.state.reading_as = None


async def _bearer_dispatch(request: Request, call_next, header: str) -> Response:
    """A request under /api/v1 that carries an Authorization header.

    The bearer decides, and any cookie is ignored. GET and HEAD pass for every
    token, as a viewer. POST passes only for a token that may write
    (`token_can_write`), as an editor at most: both caps are set in
    `api_tokens.resolve`. No other method passes. A read opens its connections
    with `current_public`, so it never sees a private item. A write does see
    them, and the write routes keep them out of the answer and off the disk
    (`services/private_guard.py`). Skipped on purpose (G68): the
    /setup redirect (no users means no tokens), the /login redirect and the
    cookie refresh — a cookie minted from the capped dict would demote the
    session (G10). One header is read, never the body (G9).
    """
    from app.services import api_tokens

    writing = request.method not in ("GET", "HEAD")
    raw = api_tokens.parse_bearer(header)
    user = api_tokens.resolve(raw) if raw else None
    if not user:
        return _v1_unauthorized("Invalid or revoked API token")
    if user.get("household_id") is None:
        return _v1_unauthorized("Invalid or revoked API token")
    can_write = bool(user.get("token_can_write"))
    if writing and (request.method != "POST" or not can_write):
        return _v1_write_refused(can_write)
    _set_request_state(request, user=user, auth_via="bearer")
    household.current_household.set(user["household_id"])
    household.current_user.set(user["id"])
    # The token's owner is in scope, but a token reads as a viewer: its
    # connections see no private item, whatever the owner's role (row 14d).
    # A write is different: it must see private rows, or a scan of one would
    # try to file a second copy of it.
    household.current_public.set(not writing)
    return await call_next(request)


def _access_refused(text: str) -> Response:
    """The auth stage's 403 for `/api` and htmx: plain text, and the event the
    page words as a toast. htmx never shows a 4xx body (G145)."""
    trigger = {"shelfRefused": {"target": "body", "kind": "access"}}
    return PlainTextResponse(text, status_code=403, headers={"HX-Trigger": json.dumps(trigger)})


def _no_library_response(request: Request, path: str) -> Response:
    """The refusal of a signed-in user who belongs to no library (D5): 403, or
    an error frame for a stream (`auth.is_stream_request`)."""
    from app.auth import is_stream_request, stream_refusal
    if is_stream_request(request):
        return stream_refusal(i18n.gettext("You are not in any library yet. Ask an owner for an invite."))
    if path == "/api" or path.startswith("/api/") or request.headers.get("hx-request"):
        return _access_refused("No library membership")
    return templates.TemplateResponse(request, "no_library.html", {}, status_code=403)


def _proxy_refused_response(request: Request, path: str, refusal: str, name: str | None) -> Response:
    """The refusal of a proxy header naming someone who may not sign in by it.

    The same split as `_no_library_response`: a stream gets an error frame, the
    one form that is translated; `/api` and htmx keep the plain English 403; a
    navigation gets the notice page.
    """
    from app.auth import PROXY_REFUSAL_TEXT, is_stream_request, stream_refusal
    if is_stream_request(request):
        text = PROXY_REFUSAL_TEXT[refusal]  # a local, never a subscript (G154)
        return stream_refusal(i18n.gettext(text))
    if path == "/api" or path.startswith("/api/") or request.headers.get("hx-request"):
        return _access_refused(PROXY_REFUSAL_TEXT[refusal])
    request.state.user = None
    return templates.TemplateResponse(
        request, "proxy_notice.html", {"kind": refusal, "name": name}, status_code=403)


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        from app.auth import (
            PAGE_OWNER_HEADER, READING_AS_HEADER, clear_reading_as_cookie, get_current_user,
            get_user_count, identify, is_stream_request, page_owner_matches, read_cookie, reading_as_marker_matches,
            reading_as_stale_page, set_auth_cookie, set_csrf_cookie, stream_refusal,
            should_refresh_token,
        )

        path = request.url.path

        # The household and user scope (Households 1a, 2b). Cleared first, so
        # no value from an outer context (the unit suite's ambient household,
        # a reused task, the previous request) reaches a route; set below once
        # the user resolves. Every get_db() the route opens copies them
        # (app/household.py). `current_public` (row 14d) is cleared here too;
        # `_bearer_dispatch` sets it for a token request. So is `current_actor`
        # (managed readers): only the reading-as cookie's resolution sets it.
        household.current_household.set(None)
        household.current_user.set(None)
        household.current_public.set(False)
        household.current_actor.set(None)

        # The UI locale (app/i18n.py), set before call_next so the route and its
        # templates run in this context and read it. The browser's choice first,
        # so the skipped prefixes below (the public /share/ page) follow it too.
        # Off only when SHELF_I18N is an off-word (0/off/false/no); then nothing
        # is set and every request stays English.
        i18n_on = i18n.enabled()
        accept_language = request.headers.get("accept-language")
        if i18n_on:
            i18n.current_locale.set(i18n.resolve(None, accept_language))

        # An invite link opened from webmail arrives without the Strict
        # session cookie, so a signed-in user would see the signup form, not
        # Accept. Bounce a cookie-less cross-site GET once, ahead of the skip
        # below (Households 2a T9, triage gemini-R3).
        if path.startswith("/join/") and not read_cookie(request, "access_token"):
            bounce = _cross_site_bounce(request)
            if bounce:
                return bounce

        # Skip auth for static assets
        if path.startswith(_SKIP_AUTH_PREFIXES):
            return await call_next(request)

        # /api/v1 answers machines: a bearer token or a cookie, and 401 JSON
        # rather than the /login redirect. A bearer is read nowhere else (G117).
        # The proxy's identity header is never read here (design §2.3).
        identity = None
        if _is_v1(path):
            header = request.headers.get("authorization")
            if header is not None:
                return await _bearer_dispatch(request, call_next, header)
            user = get_current_user(request)
            if not user:
                return _v1_unauthorized("Sign in or send an API token")
            auth_via = "cookie"
        else:
            # The trusted proxy's header when proxy sign-in is on and the
            # socket peer is that proxy (and then never the cookie); the
            # session cookie otherwise. One resolver, shared with /join/.
            identity = identify(request)
            user, auth_via = identity.user, identity.via
            # identify's own DB block is closed: logging is safe here (G3).
            proxy_trust.report_refusal(request, identity, _log_name)
        _set_request_state(request, user=user, auth_via=auth_via, identity=identity)
        stale_reading_as = False
        # The saved language first, so the no-library page below speaks it
        # too (triage gemini-R10).
        if i18n_on and user and user.get("language"):
            i18n.current_locale.set(i18n.resolve(user["language"], accept_language))
        if user:
            if user.get("household_id") is None and path not in _SKIP_AUTH_PATHS:
                # A session with no library (Households 2a, D5). Not a redirect
                # to /login, which would loop; /logout stays reachable above.
                # A page navigation gets a page; /api/ and htmx keep the text.
                return _no_library_response(request, path)
            household.current_household.set(user.get("household_id"))
            household.current_user.set(user["id"])
            # Reading as (managed readers, design §3). The cookie is a hint:
            # it counts only when a guardian row joins the signed-in person
            # to that managed reader in the active library, re-read on every
            # request. The connection opens under the household and the
            # guardian just set (G174). A match reads as the reader with the
            # guardian as the actor; request.state.user, the gate role and
            # auth_via stay the signed-in person's. Anything else is stale,
            # ignored here and deleted after the route has run.
            raw_reading_as = read_cookie(request, household.READING_AS_COOKIE)
            if raw_reading_as is not None:
                from app.services import guardians
                with get_db() as db:
                    reader = guardians.acting_reader(db, user["id"], raw_reading_as)
                if reader:
                    household.current_user.set(reader["id"])
                    household.current_actor.set(user["id"])
                    request.state.reading_as = reader
                else:
                    stale_reading_as = True

        # Setup wizard: if no users exist, redirect everything to /setup
        if path not in _SKIP_AUTH_PATHS:
            if get_user_count() == 0:
                return RedirectResponse(url="/setup", status_code=303)

        # A valid proxy header naming someone who may not sign in by it (an
        # unknown name, or a server admin without the opt-in). After the
        # /setup redirect, so a fresh install behind the proxy still reaches
        # the wizard (G6).
        if identity is not None and identity.refusal and path not in _SKIP_AUTH_PATHS:
            return _proxy_refused_response(request, path, identity.refusal, identity.name)

        # Login redirect: if users exist but no session, redirect to /login
        # (skip for POST /login, POST /setup to avoid blocking form submissions).
        # A cross-site page navigation arrives without the Strict cookie, so it
        # is re-requested once same-origin first — /login included, where a
        # live session then goes on to / (or where the `next` word leads).
        if not user and (path not in _SKIP_AUTH_PATHS or path == "/login"):
            if get_user_count() > 0:
                bounce = _cross_site_bounce(request)
                if bounce:
                    return bounce
                # A stream would show the page of a 303 as "Connection lost",
                # so it gets the reason as an error frame (G125).
                if is_stream_request(request):
                    return stream_refusal(i18n.gettext("You are signed out, so nothing was started. Sign in in another tab, then try again here."))
                # htmx would follow a 303 and paste the sign-in page into the
                # old one, so it is told to leave the page instead. No `next`
                # word: the path is a fragment's, not the page's.
                if path != "/login" and request.headers.get("HX-Request"):
                    return auth_required_response(request)
                # The scope's path, because request.url drops a trailing newline.
                # The word is never the request's own text (G138).
                word = sign_in_return.word_for(request.scope["path"]) if request.method == "GET" else None
                if word:
                    return RedirectResponse(url=f"/login?next={word}", status_code=303)
                if path != "/login":
                    return RedirectResponse(url="/login", status_code=303)

        # A write drawn for another person (managed readers, triage codex-R3).
        # The page sends the person it was drawn for, `self` or the reader's
        # id, as a header or a `reading_as=` query word; a write whose word
        # is not the person this request resolved to is refused before the
        # route runs, so a tab left open across a switch writes nothing.
        # The page also sends the library and the signed-in person it was
        # drawn for (`X-Shelf-Page-Owner`, or `page_owner=`): somebody else
        # may have signed in in another tab. Neither value grants anything;
        # a false one can only cause a refusal, and an absent one behaves as
        # before. The query string only, never the body (G9).
        if (user and request.method in _CSRF_METHODS
                and path not in _READING_AS_EXEMPT
                and not (reading_as_marker_matches(request, request.state.reading_as)
                         and page_owner_matches(request, user, request.state.reading_as))):
            # Answered in the caller's shape (diff triage claude-m1, claude-m2):
            # htmx gets text, and HX-Refresh as the mark its script knows
            # this refusal by; a raw fetch() sends a header and reads JSON;
            # a plain form (a query word alone) is a navigation, so it gets
            # a notice page that does not say "reload", since a reload
            # would send the POST again.
            msg = i18n.gettext("This page is open for another person or library. Nothing was saved. Reload the page to go on as you are now.")
            if request.headers.get("HX-Request"):
                response = PlainTextResponse(msg, status_code=409, headers={"HX-Refresh": "true"})
            elif any(request.headers.get(h) is not None for h in (READING_AS_HEADER, PAGE_OWNER_HEADER)):
                response = JSONResponse({"ok": False, "error": msg, "message": msg}, status_code=409)
            else:
                response = reading_as_stale_page(request)
            if stale_reading_as:
                clear_reading_as_cookie(request, response)
            return response

        # A sync, an export or a sweep is a GET that changes things, opened by
        # an EventSource. Its `page_owner=` word is compared like a write's, and
        # a refusal is an error frame it can show (G125). No other GET is
        # looked at.
        if (user and request.method == "GET"
                and "text/event-stream" in request.headers.get("accept", "")
                and not page_owner_matches(request, user, request.state.reading_as)):
            response = stream_refusal(i18n.gettext("This page is open for another person or library. Nothing was started. Reload the page to go on as you are now."))
            if stale_reading_as:
                clear_reading_as_cookie(request, response)
            return response

        response = await call_next(request)

        # A reading-as cookie that resolved to no reader is deleted, unless
        # the route already set or deleted it (POST /reading-as, logout, a
        # library switch): the last Set-Cookie wins in the browser (G242).
        if stale_reading_as and not _sets_cookie(response, household.READING_AS_COOKIE):
            clear_reading_as_cookie(request, response)

        # Sliding expiry: refresh token if past half-life, preserving CSRF token.
        # Never under a header identity: the cookie there may belong to
        # someone else, and no JWT is minted on the proxy path (G10).
        # Never on a response that already sets or deletes access_token: a
        # refresh there would undo a sign-out, or put a token from before a
        # password change after the route's new one.
        if user and auth_via != "proxy" and not _sets_cookie(response, "access_token"):
            fresh_token = should_refresh_token(request, user)
            if fresh_token:
                set_auth_cookie(request, response, fresh_token, read_cookie(request, "csrf_token"))

        # A header identity carries no session cookie, so nothing else hands
        # the browser its double-submit token: top one up when it has none.
        # Also on a response CSRF itself refused, so the retry can succeed.
        # Never on /logout, or on a response that already sets csrf_token (a
        # set or a delete): the route's own cookie decision wins.
        if (auth_via == "proxy" and path != "/logout"
                and not read_cookie(request, "csrf_token")
                and not _sets_cookie(response, "csrf_token")):
            set_csrf_cookie(request, response)

        # A signed-in page is not kept by the browser, so Back after sign-out
        # cannot show it. A route's own Cache-Control wins. The local `user`,
        # not request.state.user: the proxy sign-out sets that one to None. The
        # service worker's copy of /store is in the Cache API, which ignores
        # this header, so offline Store still works.
        if (user and response.headers.get("content-type", "").startswith("text/html")
                and "cache-control" not in response.headers):
            response.headers["Cache-Control"] = "no-store"

        return response


# Writes that may carry any reading-as word: the switch itself, and signing out.
# The word's check and its names live in app.auth, shared with the archive
# download's `require_reading_as_match`.
_READING_AS_EXEMPT = frozenset({"/reading-as", "/logout"})


def _sets_cookie(response: Response, name: str) -> bool:
    """True when `response` already carries a Set-Cookie (set or delete) for `name`."""
    prefix = f"{name}=".encode("latin-1")
    return any(k == b"set-cookie" and v.lstrip().startswith(prefix)
               for k, v in response.raw_headers)


def _network(ip: str) -> str:
    """The bucket identity of a client address: IPv6 by /64, IPv4 in full."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 6:
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network((addr.packed, 64), strict=False))  # packed: drops any %zone
    return str(addr)


_SHARE_COVER_PATH = re.compile(r"/share/[^/]+/cover/\d+")

# Reads a page repeats: one per scan, one per Skip, one per thumbnail. Each row
# draws on a bucket of its own at the same per-minute limit, so a scan session
# cannot starve the rest of the UI and the UI cannot starve the scan. A row is
# not an exemption: the limiter runs before auth, so an exempt path could be
# looped at line rate by a client without a session, each request paying for
# AuthMiddleware's session lookup. A bucket per row costs one dict key.
# The page check is a POST, but it writes nothing: a plain form asks it before it
# goes out. On the general bucket it could take the last slot that the save needs.
# Matched with fullmatch on `request.url.path`, which holds no query string.
PACED_READS = (
    ("GET", re.compile(r"/api/audits/summary"), "audit-summary"),
    ("GET", re.compile(r"/api/shelf-fill/summary"), "shelf-fill-summary"),
    ("GET", re.compile(r"/api/covers/review/next"), "cover-review-skip"),
    # One per artwork choice, loaded lazily: a box set can have over 50, which
    # would otherwise spend the whole IP bucket and then refuse the pick.
    ("GET", re.compile(r"/api/items/\d+/cover-thumbnail"), "cover-thumbnail"),
    ("POST", re.compile(r"/api/page-check"), "page-check"),
)


def _paced_row(method: str, path: str) -> str | None:
    """The PACED_READS row name `method path` belongs to, else None."""
    for row_method, pattern, name in PACED_READS:
        if method == row_method and pattern.fullmatch(path):
            return name
    return None


def _refusal(request: Request, retry_after: int, *, htmx: bool = True) -> Response:
    """The limiter's refusal: a 429 with `Retry-After`, or an error frame for a
    stream (`auth.is_stream_request`).

    The frame is a 200, so it has no `Retry-After`: the wait is in its
    sentence. That sentence is in the browser's language. The limiter sits
    outside AuthMiddleware and reads `Accept-Language` itself, because the
    saved language would cost the session lookup that a refusal here avoids.

    An HTMX request gets no English text: an empty body and one
    `shelfRefused` event the page formats in its own catalog's language.
    The fixed `"target": "body"` makes htmx dispatch it on `document.body`,
    so the toast still shows when another swap has removed the control that
    sent the request. `htmx=False` (a bearer) always gets the plain body.
    `_guard_rate_limited` only sees a POST, so a sign-in never gets the frame.
    """
    from app.auth import is_stream_request, stream_refusal
    if htmx and is_stream_request(request):
        locale = i18n.resolve(None, request.headers.get("accept-language")) if i18n.enabled() else i18n.DEFAULT
        token = i18n.current_locale.set(locale)
        try:
            text = i18n.gettext("Too many requests — try again in %(n)s s")
        finally:
            i18n.current_locale.reset(token)
        return stream_refusal(text % {"n": retry_after})
    headers = {"Retry-After": str(retry_after)}
    if htmx and request.headers.get("HX-Request") == "true":
        headers["HX-Trigger"] = json.dumps(
            {"shelfRefused": {"target": "body", "kind": "rate", "retry_after": retry_after}})
        return Response(status_code=429, headers=headers)
    return PlainTextResponse("Rate limit exceeded", status_code=429, headers=headers)


def _guard_rate_limited(request: Request, response: Response, retry_after: int) -> Response:
    """The fail-closed guard on a sign-in that came through a full bucket.

    Invariant: nothing signs in through a full bucket, even when a route
    forgets the `rate_limited` flag. Any status but 429 is discarded for the
    plain refusal, its `Set-Cookie` with it. A route's own 429 page is kept,
    minus every `Set-Cookie`: AuthMiddleware may have added a sliding session
    refresh or a proxy CSRF top-up after the route returned (R7), and no
    refusal sets an auth cookie. The refresh happens on the next request.
    The kept page gets the limiter's `Retry-After`, so a route that forgets
    the header still answers with the wait.
    """
    if response.status_code != 429:
        return _refusal(request, retry_after)
    del response.headers["set-cookie"]
    response.headers["Retry-After"] = str(retry_after)
    return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Simple in-memory per-IP rate limiter for API endpoints.

    Buckets, checked in this order: sign-in (`login:<network>`, LOGIN_RPM),
    a `/api/v1` bearer (`token:<hash>`, and the IP bucket must have room),
    a PACED_READS row (`paced:<row>:<ip>`), and the general IP bucket. Each
    holds `self.rpm` hits per sliding minute unless stated.

    Every 429 it makes carries `Retry-After`: the whole seconds until the
    bucket has room, rounded up (`_retry_after`). An HTMX request gets an
    empty body and an `HX-Trigger` `shelfRefused` event the page renders in
    its own language; any other caller gets the plain `Rate limit exceeded`.
    A stream is the one refusal that is no 429: it gets 200 and an error frame
    with the wait in its sentence, in the browser's language (`_refusal`).
    A bearer refusal always has the plain body: its caller is a program.

    A sign-in over its limit is not refused here. The middleware sets
    `request.state.rate_limited` to the wait and calls the route, which
    renders its own page at 429 (design §4); `_guard_rate_limited` turns
    anything else the route answers into the plain refusal.

    Uses a bounded OrderedDict (max MAX_IPS entries) to prevent unbounded
    memory growth from rotating IPs or IPv6 address churn.
    """

    MAX_IPS = 1000
    LOGIN_RPM = 10

    def __init__(self, app, requests_per_minute: int = 60):
        super().__init__(app)
        self.rpm = requests_per_minute
        self._hits: OrderedDict[str, list[float]] = OrderedDict()

    async def dispatch(self, request: Request, call_next) -> Response:
        # Disable rate limiting when explicitly configured (e.g. test suite)
        if os.environ.get("SHELF_DISABLE_RATE_LIMIT"):
            return await call_next(request)

        # Only rate-limit API and auth endpoints
        path = request.url.path
        # A share page's covers are not charged (SR-covers): one page lazily
        # loads up to SHARE_PAGE_SIZE (500) of them against 60/min, so charging
        # them breaks the page. The share link's 128-bit token is the defence;
        # the page itself, /share/{token}, is still charged below.
        if _SHARE_COVER_PATH.fullmatch(path):
            return await call_next(request)
        if not (path.startswith(("/api/", "/share/", "/join/")) or path in ("/login", "/setup")):
            return await call_next(request)

        ip = get_client_ip(request)
        now = time.time()

        # Sign-in has its own bucket, keyed by network: browsing cannot lock a
        # user out of signing in, and IPv6 hands each client a whole /64.
        # An invite POST can create an account, so it is a sign-in too.
        if request.method == "POST" and (path in ("/login", "/setup") or path.startswith("/join/")):
            login_key = "login:" + _network(ip)
            if self._charge(login_key, now, self.LOGIN_RPM):
                return await call_next(request)
            # A full bucket: the route renders its own page with the wait
            # (design §4), reading `request.state.rate_limited`. Always a
            # positive int here; a request under the limit has no flag.
            retry_after = self._retry_after(login_key, now, self.LOGIN_RPM)
            request.state.rate_limited = retry_after
            return _guard_rate_limited(request, await call_next(request), retry_after)

        # A bearer on /api/v1 draws on its own bucket, so a dashboard behind
        # the browser's proxy starves itself, not the UI. A refused bearer is
        # charged to the IP, so rotating random tokens escapes nothing.
        token_key = self._token_key(request, path)
        if token_key:
            if len(self._recent(ip, now)) >= self.rpm:
                # A bearer needs room in both buckets, so it waits for the later.
                wait = max(self._retry_after(ip, now), self._retry_after(token_key, now))
                return _refusal(request, wait, htmx=False)
            if not self._charge(token_key, now):
                return _refusal(request, self._retry_after(token_key, now), htmx=False)
            response = await call_next(request)
            if response.status_code == 401:
                self._charge(ip, now)
            return response

        row = _paced_row(request.method, path)
        if row:
            paced_key = f"paced:{row}:{ip}"
            if not self._charge(paced_key, now):
                return _refusal(request, self._retry_after(paced_key, now))
            return await call_next(request)

        if not self._charge(ip, now):
            return _refusal(request, self._retry_after(ip, now))
        return await call_next(request)

    @staticmethod
    def _token_key(request: Request, path: str) -> str | None:
        """The bucket key of a bearer credential on /api/v1, else None.

        Parsed exactly as the auth branch parses it, so one token spelled
        `Bearer x` or `bearer   x` is one bucket. Hashed: the limiter never
        holds a token.
        """
        if not _is_v1(path):
            return None
        from app.services import api_tokens

        credential = api_tokens.parse_bearer(request.headers.get("authorization"))
        if not credential:
            return None
        return "token:" + hashlib.sha256(credential.encode()).hexdigest()[:32]

    def _recent(self, key: str, now: float) -> list[float]:
        window = now - 60
        return [t for t in self._hits.get(key, []) if t > window]

    def _retry_after(self, key: str, now: float, limit: int | None = None) -> int:
        """Whole seconds until `key` has room for one more hit, rounded up.

        Room frees when the hit at `hits[-limit]` leaves the 60 s window, so a
        client that waits exactly this long is accepted. 1 for a bucket that
        is not full; never above 60.
        """
        limit = self.rpm if limit is None else limit
        hits = self._recent(key, now)
        if len(hits) < limit:
            return 1
        return min(60, max(1, math.ceil(sorted(hits)[-limit] + 60 - now)))

    def _charge(self, key: str, now: float, limit: int | None = None) -> bool:
        """Record one hit on `key`; False (and nothing recorded) when it is full."""
        hits = self._recent(key, now)
        if len(hits) >= (self.rpm if limit is None else limit):
            return False
        hits.append(now)

        # Update entry and move to end (most-recently-seen)
        self._hits[key] = hits
        self._hits.move_to_end(key)

        # Evict the oldest key when the dict exceeds the cap
        while len(self._hits) > self.MAX_IPS:
            self._hits.popitem(last=False)
        return True


def _household_ids() -> list[int]:
    """Every household, read on a connection of its own and closed.

    A background pass then opens a new connection per household inside
    `household_scope(hid)`: the scope is fixed when a connection opens
    (Households 1a, decision 2). One iteration on every install today.

    Each pass checks its cadence once, before this loop, and writes its stamp
    and summary once, after it. The stamps are instance-wide; inside the loop
    body the first household's stamp would skip the second.
    """
    with get_db() as db:
        return household.all_household_ids(db)


_server_backoffs = Backoffs()  # "abs" and "kavita", while address and key stay
_hardcover_backoffs = Backoffs()  # by user id
_loan_backoffs = Backoffs()  # by user id, and None for the server-wide address


async def _abs_sync_pass() -> bool:
    """One ABS-sync check-and-maybe-run. Returns True when it synced.

    After a failed run (`sync()` raised, or returned an `error`) the next try
    waits per `Backoff`; a poll inside the wait returns False and logs
    nothing. A success clears the count, and so does another address or token.
    """
    from app.services import audiobookshelf

    if not feature_enabled("abs_sync"):
        return False

    intervals = {"daily": 86400, "weekly": 604800}

    with get_db() as db:
        row = db.execute("SELECT value FROM settings WHERE key = 'abs_sync_interval'").fetchone()
        interval = row["value"] if row else "off"
        if interval == "off":
            return False

        # Check last sync time
        last = db.execute("SELECT value FROM settings WHERE key = 'abs_last_sync'").fetchone()
        now = time.time()
        if last and last["value"]:
            elapsed = now - float(last["value"])
            if elapsed < intervals.get(interval, 86400):
                return False

        from app.database import get_setting
        abs_url_val = get_setting(db, "abs_url")
        abs_token_val = get_setting(db, "abs_token")

    if abs_url_val and abs_token_val:
        wait = _server_backoffs.of("abs", abs_url_val, abs_token_val)
        if wait.waiting():
            return False
        # One call: sync() scopes each library to its mapped household itself.
        try:
            result = await audiobookshelf.sync(abs_url_val, abs_token_val)
        except Exception:
            logger.exception("Periodic Audiobookshelf sync failed")
            wait.failed()
            return False
        if isinstance(result, dict) and result.get("error"):
            # Could not reach ABS: leave the stamp alone; the next try follows
            # the backoff.
            logger.warning("Periodic Audiobookshelf sync did not complete: %s", result["error"])
            wait.failed()
            return False
        wait.succeeded()
        with get_db() as db:
            db.execute(
                "INSERT INTO settings (key, value) VALUES ('abs_last_sync', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = ?",
                (str(now), str(now)),
            )
        logger.info("Periodic Audiobookshelf sync completed")
        return True
    return False


async def _periodic_abs_sync():
    """Background task: run ABS sync on schedule if configured."""
    while True:
        await asyncio.sleep(300)  # check every 5 minutes
        try:
            await _abs_sync_pass()
        except Exception:
            logger.exception("Periodic Audiobookshelf sync failed")


async def _kavita_sync_pass() -> bool:
    """One Kavita check-and-maybe-run. Returns True when it synced. A failed run
    waits as the Audiobookshelf one does; its stamp stays, so it is due again."""
    from app.services import kavita_sync

    if not feature_enabled("kavita"):
        return False
    server = kavita_sync.configuration()
    wait = _server_backoffs.of("kavita", server["url"], server["api_key"])
    if wait.waiting():
        return False
    try:
        synced = await kavita_sync.scheduled_sync()
    except kavita_sync.KavitaError as exc:
        logger.warning("Periodic Kavita sync did not complete: %s", exc)
        wait.failed()
        return False
    except Exception:
        logger.exception("Periodic Kavita sync failed")
        wait.failed()
        return False
    if synced:
        wait.succeeded()
    return synced


async def _periodic_kavita_sync():
    """Background task: run the Kavita sync on schedule if configured."""
    while True:
        await asyncio.sleep(300)  # check every 5 minutes
        try:
            await _kavita_sync_pass()
        except Exception:
            logger.exception("Periodic Kavita sync failed")


async def _hardcover_sync_pass() -> bool:
    """One Hardcover-sync check-and-maybe-run. Returns True when it synced.

    Per user (Households 2b, D13): `hc_sync_interval` stays instance-wide, and
    each user with an effective token is checked against their own
    `hc_last_sync`, then synced in every household they belong to, any role.
    Each connection opens inside both scopes (G174), so the statuses land on
    that user's rows. A user's stamp is written after one household succeeds,
    unless their Hardcover account changed during the pass: every household
    then waits for the next poll, which reads the new token.

    A user for whom every household failed waits per `Backoff`, each on their
    own, and a changed token ends that wait.
    """
    from app.services import hardcover as hc_svc
    from app.services import user_settings

    if not feature_enabled("hardcover"):
        return False

    intervals = {"daily": 86400, "weekly": 604800}

    with get_db() as db:
        row = db.execute("SELECT value FROM settings WHERE key = 'hc_sync_interval'").fetchone()
        interval = row["value"] if row else "off"
        if interval == "off":
            return False

        now = time.time()
        due = []
        for uid, token in user_settings.hardcover_sync_users(db):
            last = user_settings.get(db, uid, "hc_last_sync")
            if last and now - float(last) < intervals.get(interval, 86400):
                continue
            wait = _hardcover_backoffs.of(uid, token)
            if wait.waiting():
                continue
            due.append((uid, token, user_settings.user_household_ids(db, uid), wait))

    synced = []
    for uid, token, hids, wait in due:
        succeeded = failed = 0
        for hid in hids:
            try:
                with household.household_scope(hid), household.user_scope(uid):
                    result = await hc_svc.sync_reading_statuses(token)
                # The service answers a failed `me` lookup with an error
                # dict, not a raise: that is a failure too, so it does not
                # take the success stamp (diff review B2).
                if isinstance(result, dict) and result.get("error"):
                    logger.warning("Periodic Hardcover sync failed for user %d in household %d: %s",
                                   uid, hid, result["error"])
                    if result.get("account_changed"):
                        # `token` is the old account's. Going on would bind
                        # it again, and a stamp would hold the new account
                        # back for a whole interval. No failure either: the
                        # new token has not been tried.
                        succeeded = failed = 0
                        break
                    failed += 1
                    continue
                succeeded += 1
            except Exception:
                failed += 1
                logger.exception("Periodic Hardcover sync failed for user %d in household %d", uid, hid)
        if not succeeded:
            if failed:
                wait.failed()
            continue  # no stamp, so still due; the next try follows the backoff
        wait.succeeded()
        with get_db() as db:
            user_settings.put(db, uid, "hc_last_sync", str(now))
        synced.append(uid)
    if synced:
        logger.info("Periodic Hardcover sync completed for %d user(s)", len(synced))
    return bool(synced)


async def _periodic_hardcover_sync():
    """Background task: pull reading status changes from Hardcover on schedule."""
    while True:
        await asyncio.sleep(300)  # check every 5 minutes
        try:
            await _hardcover_sync_pass()
        except Exception:
            logger.exception("Periodic Hardcover sync failed")


_LOAN_REMINDER_INTERVAL = 86400  # at most one digest per day


async def check_loan_reminders() -> bool:
    """One reminder pass (Households 2b, D19), for loans that are due soon or
    overdue, both what a library lent and what it borrowed
    (`services/loan_reminders`). Nothing is sent before 08:00 on the server's
    clock. "The lender" below is the person who recorded the loan. Each loan goes to at
    most one digest: its lender's own when the lender has a saved notify URL
    and is still an owner or member of the loan's library; else the
    server-wide one, but only when a server admin is an owner or member of
    that library (`notify.server_wide_reaches`). Any other loan is in no
    digest; it still shows on the Lending page. A lender inside their own 24
    hours gets nothing, and their loans do not fall through to the
    server-wide digest. The server-wide stamp throttles only the server-wide
    send. A lender's digest is in the lender's language, the server-wide one
    in the server's (`i18n.library_locale`). A loan due soon is marked as
    announced only after its digest went out. An address that did not take its
    digest waits per `Backoff`, each on its own; another address or format ends
    that wait. Returns True when at least one digest was sent."""
    from app.services import loan_reminders

    if not feature_enabled("lending") or loan_reminders.too_early():
        return False

    from app.database import get_setting, set_setting
    from app.services import notify, notify_text, user_settings
    from app.services.notify import send_notification

    now = time.time()

    def _due(stamp) -> bool:
        try:
            return not stamp or now - float(stamp) >= _LOAN_REMINDER_INTERVAL
        except ValueError:
            return True

    with get_db() as db:
        url = get_setting(db, "notify_url")
        fmt = get_setting(db, "notify_format") or "ntfy"
        last = db.execute(
            "SELECT value FROM settings WHERE key = 'loan_reminder_last_sent'"
        ).fetchone()
        server_due = _due(last["value"] if last else None)

    # The loans are read per household, each on its own scoped connection.
    found = []  # (household id, loan)
    for hid in _household_ids():
        try:
            with household.household_scope(hid), get_db() as db:
                found.extend((hid, loan) for loan in loan_reminders.find(db))
        except Exception:
            logger.exception("Loan reminder read failed for household %d", hid)

    if not found:
        return False

    # Routing: memberships and settings by user id, and which libraries the
    # server-wide URL may reach, on an unscoped connection closed before any
    # send (G3).
    lenders = {loan["person"] for _, loan in found if loan["person"]}
    routes = {}  # lender id -> {"url", "fmt", "locale", "due", "loans"}
    member_of = set()
    with get_db() as db:
        reaches = {
            hid for hid in {h for h, _ in found}
            if notify.server_wide_reaches(db, hid)
        }
        for uid in sorted(lenders):
            lender_url = user_settings.get(db, uid, "notify_url")
            if not lender_url:
                continue
            routes[uid] = {
                "url": lender_url,
                "fmt": user_settings.get(db, uid, "notify_format") or "ntfy",
                "locale": notify.person_locale(db, uid),
                "due": _due(user_settings.get(db, uid, "loan_reminder_last_sent")),
                "loans": [],
            }
            member_of.update(
                (uid, row[0]) for row in db.execute(
                    "SELECT household_id FROM household_members "
                    "WHERE user_id = ? AND role IN ('owner', 'member')", (uid,)
                ).fetchall()
            )

    server_loans = []
    for hid, loan in found:
        uid = loan["person"]
        if uid in routes and (uid, hid) in member_of:
            routes[uid]["loans"].append((hid, loan))
        elif hid in reaches:
            server_loans.append((hid, loan))
        # else: no route and no server admin in that library — no digest.

    def _announced(loans) -> None:
        # After the 24-hour stamp, not before: if this fails, the loans due soon
        # are named again tomorrow. The other way round they would be sent again
        # every five minutes. One library at a time, each in its own scope.
        for hid in sorted({h for h, _ in loans}):
            with household.household_scope(hid), get_db() as db:
                loan_reminders.mark(db, [loan for h, loan in loans if h == hid])

    # The size of each digest that went out; stamped after the
    # read connections above are closed, logged after the stamp (G3).
    sent = []

    async def _deliver(uid, url, fmt, locale, loans, stamp) -> None:
        # `uid` is None for the server-wide address.
        wait = _loan_backoffs.of(uid, url, fmt)
        if wait.waiting():
            return
        # One address's failure — a URL the client cannot parse, or a stamp
        # for a user deleted mid-send — must not stop the ones after it
        # (diff review B1). Logged outside the stamp's connection (G3).
        try:
            title, body = notify_text.loan_digest(locale, [loan for _, loan in loans])
            if not await send_notification(url, title, body, fmt):
                wait.failed()  # `notify` has logged why
                return
            with get_db() as db:
                stamp(db)
            wait.succeeded()
            sent.append(len(loans))
            _announced(loans)
        except Exception as exc:
            wait.failed()
            # Type name only (G76): an httpx error's text can carry the URL.
            logger.warning("Loan reminder for %s failed: %s",
                           "the server-wide address" if uid is None else f"lender {uid}",
                           type(exc).__name__)

    for uid in sorted(routes):
        r = routes[uid]
        if r["loans"] and r["due"]:
            await _deliver(uid, r["url"], r["fmt"], r["locale"], r["loans"],
                           lambda db, uid=uid: user_settings.put(
                               db, uid, "loan_reminder_last_sent", str(now)))

    if server_loans and url and server_due:
        await _deliver(None, url, fmt, i18n.library_locale(), server_loans,
                       lambda db: set_setting(db, "loan_reminder_last_sent", str(now)))

    for count in sent:
        logger.info("Loan reminder digest sent (%d loans)", count)
    return bool(sent)


async def _periodic_loan_reminders():
    """Background task: check the loans that are due and send the daily digest."""
    while True:
        await asyncio.sleep(300)  # check every 5 minutes
        try:
            await check_loan_reminders()
        except Exception:
            logger.exception("Loan reminder check failed")


_PRICE_ALERT_INTERVAL = 86400  # at most one pass per day — each costs ISBNdb lookups


async def check_price_alerts() -> bool:
    """One price-alert pass: look up the list price of the wishlist's next
    batch of books, record it, and send each library's digest of its drops to
    that library's own people (`notify.notify_targets`). Returns True when a
    pass ran.

    Unlike the loan digest, the stamp is written whether or not the digest was
    sent or accepted: the expensive part is the ISBNdb lookups, and re-running
    them five minutes later is what the throttle exists to prevent.
    """
    if not feature_enabled("price_alerts"):
        return False

    from app.database import get_setting, set_setting
    from app.services import notify, price_alerts

    with get_db() as db:
        # get_setting, so the ISBNDB_API_KEY env override and decryption count (G15).
        api_key = get_setting(db, "isbndb_api_key")
        if not api_key:
            return False
        last = get_setting(db, "price_alert_last_run")
        now = time.time()
        try:
            if last and now - float(last) < _PRICE_ALERT_INTERVAL:
                return False
        except ValueError:
            pass  # an unreadable stamp runs the pass and is overwritten below
        threshold = price_alerts.get_threshold_pct(db)
        cap = price_alerts.get_nightly_cap(db)

    # Who each library's digest reaches, read on one unscoped connection and
    # closed before any pass or send (G3, G174).
    hids = _household_ids()
    with get_db() as db:
        routes = {hid: (notify.notify_targets(db, hid), notify.library_label(db, hid))
                  for hid in hids}

    result = {"looked_up": 0, "failed": 0, "failed_status": None, "drops": 0, "sent": False}
    succeeded = 0
    for hid in hids:
        targets, library = routes[hid]
        try:
            with household.household_scope(hid):
                one = await price_alerts.run_pass(
                    api_key, threshold=threshold, cap=cap,
                    targets=targets, library=library,
                )
        except Exception:
            logger.exception("Price-alert pass failed for household %d", hid)
            continue
        succeeded += 1
        for key in ("looked_up", "failed", "drops"):
            result[key] += one[key]
        result["sent"] = result["sent"] or one["sent"]
        if one["failed_status"] is not None:
            result["failed_status"] = one["failed_status"]
    if not succeeded:
        return False  # no household's pass finished: no stamp, so the next poll retries
    with get_db() as db:
        set_setting(db, "price_alert_last_run", str(now))
        set_setting(db, "price_alert_last_summary", json.dumps({
            "looked_up": result["looked_up"], "failed": result["failed"],
            "status": result["failed_status"],
        }))
    logger.info(
        "Price-alert pass: %d looked up, %d drop(s), digest sent: %s",
        result["looked_up"], result["drops"], result["sent"],
    )
    if result["failed"]:
        logger.warning(
            "Price-alert pass: %d of %d ISBNdb lookup(s) failed (last status: %s)",
            result["failed"], result["looked_up"], result["failed_status"],
        )
    return True


async def _periodic_price_alerts():
    """Background task: run the daily wishlist price-alert pass."""
    # Tests and the E2E servers set this so no pass can call ISBNdb live.
    if os.environ.get("SHELF_DISABLE_PRICE_ALERTS"):
        return
    while True:
        await asyncio.sleep(300)  # check every 5 minutes
        try:
            await check_price_alerts()
        except Exception:
            logger.exception("Price-alert pass failed")


_RELEASE_RADAR_INTERVAL = 86400  # at most one pass per day — each costs paced Hardcover calls


async def check_release_radar() -> bool:
    """One release-radar pass: ask Hardcover about the next batch of watched
    series, record announced volumes, and send each library's digest to that
    library's own people (`notify.notify_targets`). Returns True when a pass
    ran.

    The stamp and summary are written whenever the pass returns — including
    when a refused token ended it — so a bad token costs one paced call a
    day, not one every five minutes.
    """
    if not feature_enabled("release_radar") or not feature_enabled("hardcover"):
        return False

    from app.database import get_setting, set_setting
    from app.services import notify, release_radar

    with get_db() as db:
        # get_setting, so the HARDCOVER_TOKEN env override and decryption count (G15).
        token = get_setting(db, "hardcover_token")
        if not token:
            return False
        last = get_setting(db, "release_radar_last_run")
        now = time.time()
        try:
            if last and now - float(last) < _RELEASE_RADAR_INTERVAL:
                return False
        except ValueError:
            pass  # an unreadable stamp runs the pass and is overwritten below
        cap = release_radar.get_cap(db)

    # Who each library's digest reaches, read on one unscoped connection and
    # closed before any pass or send (G3, G174).
    hids = _household_ids()
    with get_db() as db:
        routes = {hid: (notify.notify_targets(db, hid), notify.library_label(db, hid))
                  for hid in hids}

    result = {"checked": 0, "not_found": 0, "failed": 0, "outcome": "complete",
              "new": 0, "reminded": 0, "sent": False}
    succeeded = 0
    for hid in hids:
        targets, library = routes[hid]
        try:
            with household.household_scope(hid):
                one = await release_radar.run_pass(
                    token, cap=cap, targets=targets, library=library,
                )
        except Exception:
            logger.exception("Release-radar pass failed for household %d", hid)
            continue
        succeeded += 1
        for key in ("checked", "not_found", "failed", "new", "reminded"):
            result[key] += one[key]
        result["sent"] = result["sent"] or one["sent"]
        if result["outcome"] == "complete":
            result["outcome"] = one["outcome"]
    if not succeeded:
        return False  # no household's pass finished: no stamp, so the next poll retries
    with get_db() as db:
        set_setting(db, "release_radar_last_run", str(now))
        set_setting(db, "release_radar_last_summary", json.dumps(result))
    logger.info(
        "Release-radar pass: %d checked, %d not found, %d failed, %d new, "
        "%d reminded, digest sent: %s, ended: %s",
        result["checked"], result["not_found"], result["failed"], result["new"],
        result["reminded"], result["sent"], result["outcome"],
    )
    return True


async def _periodic_release_radar():
    """Background task: run the daily release-radar pass."""
    # Tests and the E2E servers set this so no pass can call Hardcover live.
    if os.environ.get("SHELF_DISABLE_RELEASE_RADAR"):
        return
    while True:
        await asyncio.sleep(300)  # check every 5 minutes
        try:
            await check_release_radar()
        except Exception:
            logger.exception("Release-radar pass failed")


async def _periodic_update_check():
    """Background task: look for a newer Shelf once a day, while the check is on."""
    while True:
        await asyncio.sleep(300)  # check every 5 minutes
        try:
            await update_check.run_if_due()
        except Exception:
            logger.exception("Update check failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # Resolve the signing key (env -> DATA_DIR/signing.key -> relocate a legacy
    # settings row) BEFORE migrate_sensitive_settings, which opens pre-July
    # legacy ciphertext with it. Do not reorder these two.
    from app.auth import get_secret_key
    get_secret_key()
    # Move sensitive settings off the legacy JWT-derived encryption key.
    # Runs every startup (idempotent), which also covers restored backups.
    from app.crypto import migrate_sensitive_settings
    migrate_sensitive_settings()
    # After init_db(): an unreadable changelog logs a warning, and that goes to
    # the database.
    release_notes.record_start(version.current())
    # Proxy sign-in verdict, logged once, outside any DB block (G3).
    proxy_trust.startup_report()
    # A backup copy left by a process that was killed. Never raises.
    backup_tmp.sweep_stray()
    # Every background task is in this list from the moment it exists, and the
    # try opens before the first one, so a failure part-way through startup
    # (cover_queue.start() reads the database) still cleans up the rest.
    tasks: list[asyncio.Task] = []
    try:
        tasks.append(asyncio.create_task(_periodic_abs_sync(), name="abs_sync"))
        tasks.append(asyncio.create_task(_periodic_kavita_sync(), name="kavita_sync"))
        tasks.append(asyncio.create_task(_periodic_hardcover_sync(), name="hardcover_sync"))
        tasks.append(asyncio.create_task(_periodic_loan_reminders(), name="loan_reminders"))
        tasks.append(asyncio.create_task(_periodic_price_alerts(), name="price_alerts"))
        tasks.append(asyncio.create_task(_periodic_release_radar(), name="release_radar"))
        tasks.append(asyncio.create_task(_periodic_update_check(), name="update_check"))
        from app.services import cover_queue
        cover_task = cover_queue.start()
        if cover_task is not None:
            cover_task.set_name("cover_queue")
            tasks.append(cover_task)
        yield
    finally:
        for task in tasks:
            task.cancel()
        # No timeout on this wait: one would return with a task still running
        # and hide which. Docker's stop limit is the last resort.
        results = await asyncio.gather(*tasks, return_exceptions=True)
        # Log only. A return or raise here would replace the exception that
        # is already leaving.
        for task, result in zip(tasks, results):
            if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                logger.error("Background task %s failed", task.get_name(), exc_info=result)


# FastAPI's /docs, /redoc and /openapi.json are off: the default schema listed
# every internal /api route, which is no contract, and the two UIs load CDN
# scripts the CSP refuses. /api/v1/openapi.json is the one schema.
#
# The one app-wide dependency: it hands each request's background tasks to
# `borrow_notify`, so hiding an item from any route sends the requester's
# decline notice after that route's response (borrow_requests.decline_pending_for_items).
app = FastAPI(title="Shelf", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
              dependencies=[Depends(borrow_notify.collect_response_tasks)])
app.add_middleware(CSRFMiddleware)
app.add_middleware(AuthMiddleware)
app.add_middleware(RateLimitMiddleware, requests_per_minute=60)
app.add_middleware(SecurityHeadersMiddleware)
# Outside every stage that can read a body: refuses an oversized one with 413
# first (app/body_limit.py). Pure ASGI, so it never buffers.
app.add_middleware(BodyLimitMiddleware)
# Only when a sub-path is set (#165): prefixes the URL in every Location /
# HX-Redirect / HX-Location / Refresh header, including the ones the stages
# above return themselves. add_middleware prepends, so it sits outside them.
if app_config.BASE_PATH:
    app.add_middleware(BasePathHeadersMiddleware, base_path=app_config.BASE_PATH)
# Outermost: records the socket peer and whether SHELF_TRUST_PROXY trusts it,
# then runs uvicorn's ProxyHeadersMiddleware to rewrite client and scheme from
# X-Forwarded-* (app/proxy_trust.py). Registered last, so it wraps everything.
# Request order, outermost first: PeerCapture(ProxyHeaders) -> [BasePathHeaders]
# -> BodyLimit -> SecurityHeaders -> RateLimit -> Auth -> CSRF.
app.add_middleware(PeerCapture)

# Exception handler for auth dependency responses
from app.auth import _ResponseException, auth_required_response

@app.exception_handler(_ResponseException)
async def auth_exception_handler(request: Request, exc: _ResponseException):
    return exc.response


# A write that names the signed-in user found the row gone (deleted after the
# request authenticated): answer as for an expired session. Catches only the
# helper's own exception, never a foreign-key IntegrityError, so a real FK bug
# still surfaces (design: gift wishlists, "Writes that name a user deleted
# mid-request").
from app.live_user import UserGone


@app.exception_handler(UserGone)
async def user_gone_handler(request: Request, exc: UserGone):
    return auth_required_response(request)


# A path id outside SQLite's INTEGER range (`app/row_ids.RowId`, #281) names no
# row, so it answers as an unknown id: 404. Only when every error is a range
# error on a path parameter; anything else keeps FastAPI's 422, including a
# non-numeric id and a static path that fell into a dynamic route (G119).
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError

_PATH_RANGE_ERRORS = frozenset({"less_than_equal", "greater_than_equal"})


@app.exception_handler(RequestValidationError)
async def row_id_range_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    path = request.url.path
    if _is_v1(path) and errors and not all(e["loc"][:1] == ("path",) and e["type"] in _PATH_RANGE_ERRORS
                                           for e in errors):
        where, field = errors[0]["loc"][0], errors[0]["loc"][-1]
        return api_v1._invalid(field if isinstance(field, str) else "body",
                               f"Invalid value: {field}" if where == "path" else "Invalid request body")  # i18n: ok — API error for programs
    if not errors or not all(e["loc"][:1] == ("path",) and e["type"] in _PATH_RANGE_ERRORS
                             for e in errors):
        return await request_validation_exception_handler(request, exc)
    if _is_v1(path):
        return api_v1._not_found()
    message = i18n.gettext("Not found")
    if "/api/" in path:
        resp = JSONResponse({"ok": False, "message": message}, status_code=404)
    else:
        resp = HTMLResponse(message, status_code=404)
    if request.headers.get("HX-Request"):
        # htmx swaps no 4xx body, so the toast is the visible channel (G145).
        resp.headers["HX-Trigger"] = items_common._toast_header(message, "error")
    return resp


# An address, method or body that no v1 route takes. The router and FastAPI's
# body parser raise these before any v1 code runs. `detail` is FastAPI's own
# key, kept because the answer had it before it had the v1 shape.
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException

_V1_HTTP_ERRORS = {
    400: ("bad_request", "The request body could not be read"),  # i18n: ok — API error for programs
    404: ("not_found", "There is nothing at this address"),  # i18n: ok — API error for programs
    405: ("method_not_allowed", "This address does not accept this method"),  # i18n: ok — API error for programs
}


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    known = _V1_HTTP_ERRORS.get(exc.status_code)
    if known is None or not _is_v1(request.url.path):
        return await http_exception_handler(request, exc)
    error, message = known
    return JSONResponse({"error": error, "ok": False, "message": message, "detail": exc.detail},
                        status_code=exc.status_code, headers=exc.headers)

# Templates
templates_dir = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))

def strip_html(value: str) -> str:
    """Render API-sourced rich text as plain text. Open Library descriptions
    mix HTML, markdown links (often spam), and emphasis markers."""
    if not value:
        return ""
    import html as html_mod
    # <br> and paragraph breaks become newlines (rendered via whitespace-pre-line)
    value = re.sub(r"<br\s*/?>|</p>\s*<p[^>]*>", "\n", value, flags=re.IGNORECASE)
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"\[([^\]]*)\]\([^)]*\)", "", value)  # markdown links, label included
    # emphasis markers; underscores only at word boundaries (snake_case stays)
    value = re.sub(r"(\*\*?)(?=\S)(.+?)(?<=\S)\1", r"\2", value)
    value = re.sub(r"(?<!\w)(__?)(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return html_mod.unescape(value).strip()

# UI translation (app/i18n.py). Newstyle gettext autoescapes and formats
# `_('%(n)s items', n=3)` itself, and every callable reads the request's locale.
templates.env.add_extension("jinja2.ext.i18n")
templates.env.install_gettext_callables(
    i18n.gettext, i18n.ngettext, newstyle=True, pgettext=i18n.pgettext,
)
# Every URL a template emits starts {{ base_path }} (#165); "" when unset.
templates.env.globals["base_path"] = app_config.BASE_PATH
templates.env.globals["current_locale"] = i18n.current_locale.get
templates.env.globals["js_catalog"] = i18n.js_catalog
templates.env.globals["language_names"] = i18n.LANGUAGE_NAMES
templates.env.globals["i18n_enabled"] = i18n.enabled

templates.env.filters["strip_html"] = strip_html
templates.env.filters["money"] = format_money
templates.env.filters["series_number"] = series_number.for_row
# One opaque path segment: unlike `|urlencode`, it encodes "/" too, so a
# name with a dot segment ("A/../B") is not normalised by the browser into
# another series' URL. Matches the JS rename landing's encodeURIComponent.
templates.env.filters["path_segment"] = lambda v: quote(str(v), safe="")
templates.env.globals["currency"] = get_currency
templates.env.globals["currencies"] = CURRENCIES
templates.env.globals["search_langs"] = SEARCH_LANGS
templates.env.globals["book_langs"] = BOOK_LANGS
templates.env.globals["book_lang_options"] = book_lang_options
templates.env.globals["book_lang_name"] = book_lang_name
templates.env.globals["disc_format_options"] = disc_format.options
templates.env.globals["format_disc_set"] = disc_format.label
templates.env.globals["digitization_takes"] = digitization_values.takes
# These two give untranslated words, so a template wraps them in _().
templates.env.globals["digitization_options"] = digitization_values.options
templates.env.globals["digitization_words"] = digitization_values.label
templates.env.globals["audible_regions"] = audnexus.REGIONS
# The creator field's label per media type — declared once in app/config.py.
# A global rather than route context, so neither host route grows a key for it.
templates.env.globals["creator_labels"] = CREATOR_LABELS
# The same map translated per request, for the add forms' data-creator-labels.
templates.env.globals["translated_creator_labels"] = lambda: {k: i18n.gettext(v) for k, v in CREATOR_LABELS.items()}
templates.env.globals["creator_label"] = creator_label
templates.env.globals["translated_publisher_labels"] = lambda: {k: i18n.gettext(v) for k, v in PUBLISHER_LABELS.items()}
templates.env.globals["publisher_label"] = publisher_label
# The item footer's "via <source>" — the same names the Browse Source filter shows.
templates.env.globals["source_label"] = source_label
# Each cover's box shape per media type — declared once in app/config.py, and
# carried as data-cover-shape so one CSS rule squares every music cover.
templates.env.globals["cover_shape"] = cover_shape
# Browse's creator column and author sort option follow the Type filter.
templates.env.globals["browse_creator_label"] = browse_creator_label
# Browse's hx-include lists are derived, not written — see app/browse_filters.py.
templates.env.globals["filter_includes"] = browse_filters.filter_includes
templates.env.globals["filter_label"] = browse_filters.filter_label
templates.env.globals["browse_filter_config"] = browse_filters.client_config
# Browse's list-view column set is derived, not written — see app/browse_columns.py.
templates.env.globals["browse_columns"] = browse_columns.COLUMNS
templates.env.globals["browse_column_config"] = browse_columns.client_config
# A template reads a flag through this one global, never a per-route context
# key, so a fragment re-rendered from a new route can't forget it — an
# unknown key raises rather than rendering as falsy.
templates.env.globals["feature_on"] = feature_enabled
templates.env.globals["nav_row"] = nav_row
# The toggle route re-renders reading_status.html with only `item` in context,
# so the status words must come from a global.
templates.env.globals["status_labels"] = status_labels
# Likewise the rating control: half-stars as display text ("3½").
templates.env.globals["stars_text"] = rating.stars_text

# Wrap TemplateResponse to auto-inject 'user' from request.state
_original_template_response = templates.TemplateResponse

def _trash_nag(user):
    """The admin Trash banner's state for this render, or None.

    Runs on every render for every user, so the role is checked here, before
    any service call: a non-admin render reaches no Trash code and no query.
    An admin's render reads the cached count (one query pair per process per
    hour). A failure means no banner this render, never a failed page — the
    same rule as the nav's settings read.
    """
    if not user or user["role"] != "admin":
        return None
    from app.services import trash
    try:
        return trash.nag_state(user)
    except Exception:
        logger.warning("Could not read the Trash count", exc_info=True)
        return None


class _BorrowNav:
    """The account menu's borrow-request state for one render (borrow requests, T8).

    Built per render from the user dict, with **no query at construction**:
    a page that never reads it (every fragment without the account menu) pays
    nothing. Both properties share one lazy `_load()`, so a render that reads
    either or both opens at most one connection.

    `.pending` — the count of requests the active library can act on. Zero with
    no query unless the active role is `admin` or `editor` and Lending is on;
    the role is tested before anything is read, as `_trash_nag` does.

    `.borrowing` — whether the account menu shows the Borrowing link
    (decision 1). False with Lending off; true with no query for a viewer or
    for a user in more than one library; otherwise whether this library holds
    a request by the user, a borrower linked to them, or an item borrowed from
    outside (#368), read on the same connection as the count.

    A failed read logs one warning and answers 0 / false: a count never fails a
    page. No module-level cache (G13) and no Jinja global (G92).
    """

    def __init__(self, user):
        self._user = user
        self._loaded = False
        self._pending = 0
        self._rows = False

    def _decides(self) -> bool:
        user = self._user
        return bool(user) and user.get("role") in ("admin", "editor") \
            and feature_enabled("lending")

    def _single_library(self) -> bool:
        return len(self._user.get("households") or ()) <= 1

    def _load(self):
        if self._loaded:
            return
        self._loaded = True
        if not self._decides():
            return
        from app.services import borrow_requests as br, borrowings as loans_in
        try:
            with get_db() as db:
                self._pending = br.pending_count(db)
                if self._single_library():
                    self._rows = br.has_borrowing_rows(db, self._user["id"]) or loans_in.has_open(db)
        except Exception:
            logger.warning("Could not read the borrow-request count", exc_info=True)
            self._pending, self._rows = 0, False

    @property
    def pending(self) -> int:
        self._load()
        return self._pending

    @property
    def borrowing(self) -> bool:
        user = self._user
        if not user or not feature_enabled("lending"):
            return False
        if not self._single_library() or user.get("role") == "viewer":
            return True
        self._load()
        return self._rows


class _ReadersNav:
    """The managed readers the signed-in person guards in the active library,
    for the account menu's "Reading as" switcher (managed readers, T7).

    Lazy like `_BorrowNav`: no query until a template iterates it, tests its
    truth or takes its length, then one connection for the render. Opened
    under the signed-in person's own household and user scope, never the
    reader's, and lists `guardians.guarded_by` for them: `{"id", "name"}`
    each. A failed read logs one warning and lists no one. No module-level
    cache (G13) and no Jinja global (G92).
    """

    def __init__(self, user):
        self._user = user
        self._rows = None

    def _load(self) -> list:
        if self._rows is None:
            self._rows = []
            user = self._user
            if user and user.get("household_id"):
                from app.services import guardians
                try:
                    with household.household_scope(user["household_id"]), \
                            household.user_scope(user["id"]), get_db() as db:
                        self._rows = guardians.guarded_by(db, user["id"])
                except Exception:
                    logger.warning("Could not read the readers list", exc_info=True)
                    self._rows = []
        return self._rows

    def __iter__(self):
        return iter(self._load())

    def __len__(self) -> int:
        return len(self._load())

    def __bool__(self) -> bool:
        return bool(self._load())


class _NoticeBell:
    """The header's bell for one render (`app/services/notices.py`).

    Built like `_BorrowNav`, with **no query at construction**: a fragment,
    which draws no header, pays nothing. No module-level cache (G13) and no
    Jinja global (G92).

    `.shown`: does this person have a bell? Their role and the feature flags
    decide. Not while reading as a managed reader: the screen may be in a
    child's hands, and opening the bell would mark the guardian's notices.

    `.new`: is the dot lit? Asked once per render, on one connection. A failed
    read logs one warning and answers no: the bell never fails a page.
    """

    def __init__(self, user, reading_as):
        self._user = None if reading_as else user
        self._kinds = None
        self._new = None

    def _allowed(self):
        if self._kinds is None:
            from app.services import notices as notice_rules
            self._kinds = notice_rules.kinds(self._user)
        return self._kinds

    @property
    def shown(self) -> bool:
        return bool(self._allowed())

    @property
    def new(self) -> bool:
        if self._new is None:
            self._new = False
            allowed = self._allowed()
            if allowed:
                from app.services import notices as notice_rules
                try:
                    build = version.current()
                    with get_db() as db:
                        # One read snapshot (G228): the update check's switch and
                        # its answer must come from the same moment.
                        db.execute("BEGIN")
                        self._new = notice_rules.has_new(db, self._user, allowed, build)
                except Exception:
                    logger.warning("Could not read the notices", exc_info=True)
        return self._new

    @property
    def household_id(self) -> int | None:
        """The library this page is drawn for; the form sends it back (G226)."""
        return self._user["household_id"] if self._user else None


def _household_context(user):
    """`household` and `households` for every render (Households 2a, design §2).

    Built from the user dict AuthMiddleware already resolved: no second
    query, and no Jinja global (G92), so a hand-built environment still
    renders every fragment. Templates guard each read with `{% if household %}`.
    """
    if not user or not user.get("household_id"):
        return None, []
    labelled = [{**h, "role_label": libraries.ROLE_LABELS.get(h["role"], h["role"])}
                for h in user.get("households") or ()]
    active = next((h for h in labelled if h["id"] == user["household_id"]), None)
    return active, labelled


def _page_drawn_for(user, reading_as) -> str:
    """The page-owner value for base.html's tag, or "" without a library
    (signed out, or a person who belongs to none)."""
    from app.auth import page_owner
    if not user or not user.get("household_id"):
        return ""
    return page_owner(user, reading_as)


def _template_response_with_user(request_or_self, *args, **kwargs):
    # Handle both templates.TemplateResponse(request, name, ctx) patterns
    if hasattr(request_or_self, 'state'):
        request = request_or_self
    elif args and hasattr(args[0], 'state'):
        request = args[0]
    else:
        return _original_template_response(request_or_self, *args, **kwargs)

    # Find the context dict and inject user + the nav tabs that user can see
    from app.nav import visible_tabs
    user = getattr(request.state, "user", None)
    trash_nag = _trash_nag(user)
    borrow_nav = _BorrowNav(user)
    reading_as = getattr(request.state, "reading_as", None)
    readers_nav = _ReadersNav(user)
    bell = _NoticeBell(user, reading_as)
    active, memberships = _household_context(user)
    # Assigned below, not a default: no route may replace the page's owner.
    page_drawn_for = _page_drawn_for(user, reading_as)
    context = kwargs.get('context', None)
    if context is None:
        # Context is a positional arg (3rd after request, name)
        for i, a in enumerate(args):
            if isinstance(a, dict):
                a.setdefault("user", user)
                a.setdefault("nav_tabs", visible_tabs(user))
                a.setdefault("trash_nag", trash_nag)
                a.setdefault("borrow_nav", borrow_nav)
                a.setdefault("reading_as", reading_as)
                a.setdefault("readers_nav", readers_nav)
                a.setdefault("bell", bell)
                a.setdefault("household", active)
                a.setdefault("households", memberships)
                a["page_drawn_for"] = page_drawn_for
                break
    else:
        context.setdefault("user", user)
        context.setdefault("nav_tabs", visible_tabs(user))
        context.setdefault("trash_nag", trash_nag)
        context.setdefault("borrow_nav", borrow_nav)
        context.setdefault("reading_as", reading_as)
        context.setdefault("readers_nav", readers_nav)
        context.setdefault("bell", bell)
        context.setdefault("household", active)
        context.setdefault("households", memberships)
        context["page_drawn_for"] = page_drawn_for

    return _original_template_response(request_or_self, *args, **kwargs)

templates.TemplateResponse = _template_response_with_user
app.state.templates = templates

# Static files.
# StaticFiles sends ETag/Last-Modified but no Cache-Control, so browsers fall
# back to RFC 9111 heuristic freshness and can serve stale assets for weeks
# after an upgrade (issue #21). `no-cache` forces revalidation on every use;
# the existing validators turn that into cheap 304s. file_response() is the
# one hook both 200 and 304 responses flow through.
class CacheControlStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


static_dir = Path(__file__).parent.parent / "static"


# Above both mounts, which would otherwise answer this path first (G119).
@app.get("/static/manifest.webmanifest")
async def web_manifest():
    """The manifest file plus its `id`, the identity of every installed app.

    Never change the `id`. Apps installed before it existed are known by their
    old start_url, `<base path>/store`, so any other value makes the browser
    treat Shelf as a different app. It is not in the file because it resolves
    against the origin, not the manifest's address: a fixed "/store" is wrong
    under a sub-path.
    """
    manifest = json.loads((static_dir / "manifest.webmanifest").read_text(encoding="utf-8"))
    manifest["id"] = f"{app_config.BASE_PATH}/store"
    return JSONResponse(
        manifest,
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


# The service worker answers the /static/... paths in its PRECACHE from its own
# cache, so right after an upgrade it hands out the previous release's files.
# /static/live is the same directory at an address no worker lists: every page
# but Store loads the shared files from here. It must be mounted first, because
# Starlette takes the first mount that matches and /static would claim it.
app.mount("/static/live", CacheControlStaticFiles(directory=str(static_dir)), name="static-live")
app.mount("/static", CacheControlStaticFiles(directory=str(static_dir)), name="static")

class PrivateStaticFiles(CacheControlStaticFiles):
    """`private, no-cache`: revalidated every load, and never kept by a shared cache.

    For covers only: app/routers/cover_files.py serves through its
    `file_response`, unmounted. Covers sit behind a session now (SR-covers), so
    a proxy must not keep a copy to hand to the next visitor; /static stays
    plain `no-cache`.
    """

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "private, no-cache"
        return response


# Serve cached covers from data volume (same staleness bug: covers are
# overwritten in place at a stable path, so they need revalidation too).
# Behind AuthMiddleware: /covers/ is not in _SKIP_AUTH_PREFIXES.
COVERS_DIR.mkdir(parents=True, exist_ok=True)
# Households 1a: a household-scoped route, not a StaticFiles mount, included
# here, ahead of every other router (G119). app/routers/cover_files.py.
from app.routers import cover_files  # noqa: E402
app.include_router(cover_files.router)

# Health check (unauthenticated, for container orchestration)
@app.get("/health")
async def health():
    try:
        with get_db() as db:
            db.execute("SELECT 1")
        return {"status": "ok"}
    except Exception:
        return PlainTextResponse("Database unavailable", status_code=503)


# Routers
app.include_router(auth_routes.router)
app.include_router(pages.router)
app.include_router(setup_guide.router)
app.include_router(version_page.router)
app.include_router(libraries.router)
app.include_router(libraries.page_router)
app.include_router(account.page_router)
app.include_router(account_abs.router)
app.include_router(join.router)
app.include_router(sharing.router)
app.include_router(sharing.page_router)
app.include_router(readers.router)
# Before items.router: tags.router owns the static POST /api/items/bulk-tags,
# which items.py's POST /items/{item_id} would otherwise match first.
app.include_router(tags.router)
app.include_router(items.router)
app.include_router(items_browse.router)
# items.py was split by feature area (Lever 5); all four share the /api prefix.
app.include_router(items_covers.router)
app.include_router(items_covers_bulk.router)
app.include_router(cover_review.router)
app.include_router(cover_review_actions.router)
app.include_router(items_csv.router)
app.include_router(items_catalog.router)
app.include_router(items_rating.router)
app.include_router(items_reads.router)
app.include_router(digitization.router)
app.include_router(trip.router)
app.include_router(journal.router)
app.include_router(reading_goals.router)
app.include_router(up_next.router)
app.include_router(saved_searches.router)
app.include_router(notices.router)
app.include_router(items_board_games.router)
app.include_router(items_music_scan.router)
app.include_router(scan_check.router)
app.include_router(locations.router)
app.include_router(location_order.router)
app.include_router(location_page.router)
app.include_router(platforms.router)
app.include_router(settings.router)
app.include_router(sync.router)
app.include_router(checkouts.router)
app.include_router(borrow_requests.router)
app.include_router(borrowings.router)
app.include_router(borrow_requests.page_router)
app.include_router(gifts.router)
app.include_router(gifts.page_router)
app.include_router(valuation.router)
app.include_router(hardcover.router)
app.include_router(store.router)
app.include_router(series.router)
app.include_router(series_tags.router)
app.include_router(upcoming.router)
app.include_router(upcoming.page_router)
app.include_router(api_v1.router)
app.include_router(api_v1_write.router)
app.include_router(api_token_routes.router)
app.include_router(share.router)
app.include_router(item_copies.router)
app.include_router(item_contents.router)
app.include_router(copy_departures.router)
app.include_router(scan_copy.router)
app.include_router(intake.router)
app.include_router(archive.router)
app.include_router(music.router)
app.include_router(shelf_fill.router)
app.include_router(fill_sessions.router)
app.include_router(romm.router)
app.include_router(komga.router)
app.include_router(kavita.router)
app.include_router(periodicals.router)
app.include_router(related_media.router)
app.include_router(trash.router)
app.include_router(trash.page_router)
app.include_router(labels.router)
app.include_router(labels.page_router)
app.include_router(labels.item_router)
app.include_router(audits.router)
app.include_router(audits.page_router)
app.include_router(duplicates.router)
app.include_router(duplicates.page_router)
