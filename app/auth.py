import json
import logging
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

import bcrypt
import jwt
from fastapi import Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.requests import cookie_parser

import app.config as app_config
from app import i18n, next_page, proxy_trust
from app.config import SECRET_KEY, JWT_ALGORITHM, JWT_EXPIRY_SECONDS
from app.database import get_db
from app.household import LIBRARY_COOKIE, MEMBER_TO_GATE, READING_AS_COOKIE
from app.i18n import N_

logger = logging.getLogger(__name__)

# The gate words. Since Households 2a a user's role is read from their
# membership of the ACTIVE library: "admin" means that library's owner,
# "editor" a member, "viewer" a viewer. Instance duties (settings, accounts,
# integrations, backups, logs) are `require_server_admin()`, not "admin".
ROLE_LEVELS = {"viewer": 1, "editor": 2, "admin": 3}

#: The shortest password accepted: by every form that sets one and by the
#: reset command (`app/cli.py`).
PASSWORD_MIN = 8

_cached_secret_key: str | None = None


SIGNING_KEY_FILE = "signing.key"


def _prune_legacy_secret_key_row() -> None:
    """Delete a pre-0.30 ``secret_key`` settings row, if one is there.

    Runs on every cold resolve rather than once: a restored old backup brings
    the row back, and restore already invalidates every session and asks for a
    restart, so this catches it with no new hook.  ``SELECT`` first so the
    common case does no write at all and the write happens exactly once, on
    the first start after upgrading.

    Failure is warned about and swallowed.  This is hardening with no bearing
    on the key already resolved, and an install that sets ``SECRET_KEY`` must
    not gain a startup failure mode it did not have before.
    """
    removed = False
    try:
        with get_db() as db:
            if db.execute("SELECT 1 FROM settings WHERE key = 'secret_key'").fetchone():
                db.execute("DELETE FROM settings WHERE key = 'secret_key'")
                removed = True
    except sqlite3.Error as e:
        # Logged outside the block above (G3) — SQLiteHandler opens a second
        # connection and would block on our write until SQLite's busy timeout.
        logger.warning("Could not remove the legacy signing-key settings row: %s", e)
        return
    if removed:
        logger.info(
            "Legacy signing-key settings row removed; the key file is authoritative"
        )


def get_secret_key() -> str:
    """JWT signing key — env var, else DATA_DIR/signing.key, else generated.

    Process-cached, so token minting and verification gain no filesystem read
    per request.  Resolution order on the cold path:

    1. ``SECRET_KEY`` env var → use it.  The key file is never read or
       written.  A leftover ``secret_key`` row is pruned anyway, so the "no
       key material in the database" invariant holds on every install.
    2. ``DATA_DIR/signing.key`` present and non-empty → use it, and prune a
       ``secret_key`` row if one is also present (a restored pre-0.30 backup).
    3. A ``secret_key`` row and no usable file → **relocate the value, never
       change it**: write it to the file, read it back, and delete the row
       only once they match.  On an OSError, or a mismatch, keep the row and
       keep using its value exactly as before, warn, and remove a mismatching
       file.  A crash between the write and the delete leaves both, and the
       next start takes path 2 and deletes the row — idempotent.
    4. Neither → generate into the file.  If *that* write fails, degrade to
       the pre-0.30 behaviour (insert the row) and warn.

    Preserving the value is what keeps sessions alive across the upgrade, and
    it is also what keeps ``crypto.migrate_sensitive_settings`` correct: it
    opens pre-July legacy ciphertext with ``get_secret_key()``, so changing
    the value would make those settings permanently unreadable.  ``lifespan``
    calls this *before* that migration — preserve the order, do not assume it.

    Nothing here raises out of ``lifespan`` on a file error.  A raise there is
    a boot loop whose only symptom is that nobody can log in, and the
    relocation is an improvement, not a precondition: a failed write degrades
    to exactly the behaviour the operator had before upgrading.
    """
    global _cached_secret_key
    if _cached_secret_key:
        return _cached_secret_key

    from app import crypto

    if SECRET_KEY:
        _cached_secret_key = SECRET_KEY
        _prune_legacy_secret_key_row()
        return _cached_secret_key

    file_key = crypto._read_keyfile(SIGNING_KEY_FILE)
    if file_key:
        _cached_secret_key = file_key
        _prune_legacy_secret_key_row()
        return _cached_secret_key

    # No usable key file. One connection covers the row read, the relocation's
    # delete and the fresh-install fallback insert; the outcome is gathered
    # here and every log line emitted after the block closes (G3).
    outcome = ""
    detail = ""
    with get_db() as db:
        row = db.execute("SELECT value FROM settings WHERE key = 'secret_key'").fetchone()
        row_key = row["value"] if row and row["value"] else None

        if row_key:
            key = row_key  # the fallback in every arm below: never re-key
            try:
                crypto._write_keyfile(SIGNING_KEY_FILE, row_key)
            except OSError as e:
                outcome = "kept"
                detail = f"could not write {SIGNING_KEY_FILE}: {e.strerror or e}"
            else:
                if crypto._read_keyfile(SIGNING_KEY_FILE) == row_key:
                    db.execute("DELETE FROM settings WHERE key = 'secret_key'")
                    outcome = "relocated"
                else:
                    crypto._unlink_keyfile(SIGNING_KEY_FILE)
                    outcome = "kept"
                    detail = f"{SIGNING_KEY_FILE} did not read back identical"
        else:
            key = secrets.token_hex(32)
            try:
                crypto._write_keyfile(SIGNING_KEY_FILE, key)
            except OSError as e:
                db.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES ('secret_key', ?)",
                    (key,),
                )
                # Read back what was stored — another process may have beaten us
                stored = db.execute(
                    "SELECT value FROM settings WHERE key = 'secret_key'"
                ).fetchone()
                key = stored["value"]
                outcome = "kept"
                detail = f"could not write {SIGNING_KEY_FILE}: {e.strerror or e}"

    _cached_secret_key = key
    if outcome == "relocated":
        logger.info(
            "Signing key moved to %s; settings row removed", SIGNING_KEY_FILE
        )
    elif outcome == "kept":
        logger.warning(
            "Signing-key hardening skipped — the key stays in the database (%s). "
            "Make the data directory writable and restart to complete the move.",
            detail,
        )
    return _cached_secret_key


# settings key: the highest token_version a deleted user held, so a restore still outranks it.
TOKEN_VERSION_HIGH_WATER = "token_version_high_water"


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())


def create_token(user_id: int, username: str, role: str, display_name: str | None = None, token_version: int = 1) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "display_name": display_name or username,
        "tv": token_version,
        "iat": now,
        "exp": now + timedelta(seconds=JWT_EXPIRY_SECONDS),
    }
    return jwt.encode(payload, get_secret_key(), algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, get_secret_key(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        logger.debug("Expired JWT token presented")
        return None
    except jwt.InvalidTokenError:
        logger.warning("Invalid JWT token presented")
        return None


def read_cookie(request: Request, name: str, default: str | None = None) -> str | None:
    """The value of the cookie Shelf set, when a same-name cookie also exists.

    Under SHELF_BASE_PATH the session pair is scoped to the sub-path, and the
    host may hold another `access_token` / `csrf_token` at `Path=/` — another
    app's, or this Shelf's from before the setting. A browser sends the
    longer-path cookie first (RFC 6265 §5.4); `request.cookies` keeps the
    last of a repeated name, so it would read the `/` one and never the one
    Shelf just set. Read the first occurrence instead, which is also the one
    the page scripts read (#165, diff review F1; GOTCHAS G163).
    """
    if not app_config.BASE_PATH:
        return request.cookies.get(name, default)
    for chunk in request.headers.get("cookie", "").split(";"):
        key, sep, _ = chunk.partition("=")
        if sep and key.strip() == name:
            value = cookie_parser(chunk).get(name)
            if value is not None:
                return value
    return default


def set_auth_cookie(request: Request, response: Response, token: str, csrf_token: str | None = None) -> None:
    """Set the session pair: the `access_token` JWT and its `csrf_token`.

    Sets nothing when proxy sign-in is on and the request came from the
    trusted proxy (`from_proxy_peer`): no JWT exists on the header path
    (G5), and a cookie set there would be ignored on the next request anyway.
    Keyed on the peer, not on `request.state.auth_via`, so it also covers
    the routes Auth skips or reaches anonymously (`/setup`, `/join/`).
    `AuthMiddleware` tops up the `csrf_token` alone for a header identity.
    """
    if from_proxy_peer(request):
        return
    # The browser-facing scheme: app/proxy_trust.py rewrites it from
    # X-Forwarded-Proto only for SHELF_TRUST_PROXY peers, so an untrusted peer
    # cannot claim https.
    secure = request.url.scheme == "https"
    # Scoped to the sub-path Shelf is served under (#165), so a host that serves
    # other apps beside it never sends them Shelf's session.
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        secure=secure,
        samesite="strict",
        max_age=JWT_EXPIRY_SECONDS,
        path=app_config.BASE_PATH or "/",
    )
    set_csrf_cookie(request, response, csrf_token)


def set_csrf_cookie(request: Request, response: Response, value: str | None = None) -> str:
    """Set the double-submit `csrf_token` cookie (readable by JS) and return its value.

    The one definition of the cookie's attributes: Secure from the
    browser-facing scheme, scoped to the base path like the session (#165).
    A fresh random token when `value` is None.
    """
    if value is None:
        value = secrets.token_hex(32)
    response.set_cookie(
        key="csrf_token",
        value=value,
        httponly=False,
        secure=request.url.scheme == "https",
        samesite="strict",
        max_age=JWT_EXPIRY_SECONDS,
        path=app_config.BASE_PATH or "/",
    )
    return value


def clear_auth_cookie(response: Response) -> None:
    paths = [app_config.BASE_PATH or "/"]
    # An install that turned SHELF_BASE_PATH on still holds a path=/ pair from
    # before; without this second delete, logout leaves it and the user is
    # signed straight back in (#165).
    if app_config.BASE_PATH:
        paths.append("/")
    for path in paths:
        response.delete_cookie(key="access_token", path=path)
        response.delete_cookie(key="csrf_token", path=path)


LIBRARY_COOKIE_MAX_AGE = 365 * 24 * 3600


def set_library_cookie(request: Request, response: Response, household_id: int) -> None:
    """Record which library this browser is looking at (design §2, D4).

    A hint only: every request re-checks it against the user's memberships.
    HttpOnly and SameSite=Strict like the session; Secure follows the
    browser-facing scheme; scoped to the base path like the session pair.
    """
    response.set_cookie(
        key=LIBRARY_COOKIE,
        value=str(int(household_id)),
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        max_age=LIBRARY_COOKIE_MAX_AGE,
        path=app_config.BASE_PATH or "/",
    )


def clear_library_cookie(request: Request, response: Response) -> None:
    """Delete the hint, at the path `set_library_cookie` set it — and, under
    SHELF_BASE_PATH, at `/` too, as `clear_auth_cookie` does for a pair set
    before the base path was turned on (#165)."""
    paths = [app_config.BASE_PATH or "/"]
    if app_config.BASE_PATH:
        paths.append("/")
    for path in paths:
        response.delete_cookie(
            key=LIBRARY_COOKIE,
            path=path,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
        )


def set_reading_as_cookie(request: Request, response: Response, reader_id: int) -> None:
    """Record which managed reader this browser reads as (managed readers, §3).

    A session cookie (no `max_age`): closing the browser ends reading as.
    SameSite=Strict, Secure following the browser-facing scheme, scoped to
    the base path like the session pair. **Not** HttpOnly: the page script
    compares it with the reader a tab was drawn for (impl plan finding 4).
    It grants nothing; every request re-checks it against the guardian rows.
    """
    response.set_cookie(
        key=READING_AS_COOKIE,
        value=str(int(reader_id)),
        httponly=False,
        secure=request.url.scheme == "https",
        samesite="strict",
        path=app_config.BASE_PATH or "/",
    )


def clear_reading_as_cookie(request: Request, response: Response) -> None:
    """Delete the reading-as cookie at the path `set_reading_as_cookie` set it
    and, under SHELF_BASE_PATH, at `/` too, as `clear_auth_cookie` does.

    Only when the request carries one: every path a Shelf cookie can hold is
    sent with every Shelf request, so a request without it has nothing to
    delete, and sign-in and sign-out keep their exact cookie set.
    """
    if read_cookie(request, READING_AS_COOKIE) is None:
        return
    paths = [app_config.BASE_PATH or "/"]
    if app_config.BASE_PATH:
        paths.append("/")
    for path in paths:
        response.delete_cookie(
            key=READING_AS_COOKIE,
            path=path,
            httponly=False,
            secure=request.url.scheme == "https",
            samesite="strict",
        )


def _active_library_hint(request: Request) -> int | None:
    """The `shelf_library` cookie as an id, or None. It grants nothing."""
    raw = read_cookie(request, LIBRARY_COOKIE)
    try:
        value = int(raw) if raw is not None else None
    except ValueError:
        return None
    return value if value is not None and value > 0 else None


def resolve_memberships(db, user_id: int, wanted: int | None) -> dict:
    """The user's libraries and the active one (Households 2a, design §2).

    The active library is the one `wanted` names when the user belongs to it,
    else the lowest-id membership. Read on every request, so a removed
    membership takes effect on the next one. No membership gives
    `household_id` None and `role` None, which every gate refuses.
    """
    rows = db.execute(
        "SELECT m.household_id, m.role, m.can_see_wishlist, h.name FROM household_members m "
        "JOIN households h ON h.id = m.household_id "
        "WHERE m.user_id = ? ORDER BY m.household_id",
        (user_id,),
    ).fetchall()
    # The gift-ideas flag counts only for a viewer (gift wishlists, decision 9).
    households = [
        {"id": r["household_id"], "name": r["name"], "role": r["role"],
         "can_see_wishlist": bool(r["can_see_wishlist"]) and r["role"] == "viewer"}
        for r in rows
    ]
    active = next((h for h in households if h["id"] == wanted), households[0] if households else None)
    return {
        "household_id": active["id"] if active else None,
        "household_name": active["name"] if active else None,
        "household_role": active["role"] if active else None,
        "role": MEMBER_TO_GATE[active["role"]] if active else None,
        "can_see_wishlist": active["can_see_wishlist"] if active else False,
        "households": households,
    }


def get_current_user(request: Request) -> dict | None:
    """Resolve the session to its users row and its active library.

    The JWT proves the session; identity comes from the row, and the role from
    the user's membership of the active library (Households 2a). A token whose
    version or username no longer matches the row (a password change, an id
    reused after a restore) resolves to no session.
    """
    token = read_cookie(request, "access_token")
    if not token:
        return None
    payload = decode_token(token)
    if not payload:
        return None

    user_id = int(payload["sub"])
    with get_db() as db:
        row = db.execute(
            "SELECT username, display_name, token_version, language, is_server_admin, managed "
            ", (SELECT value FROM user_settings WHERE user_id = users.id AND key = 'theme') AS theme "
            "FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not row or row["token_version"] != payload.get("tv", 1):
            return None
        if row["managed"]:
            # A managed reader has no session of its own.
            return None
        if row["username"].casefold() != str(payload.get("username", "")).casefold():
            return None
        return _session_user(db, request, user_id, row)


def _session_user(db, request: Request, user_id: int, row) -> dict:
    """The resolved-user dict, built from a `users` row on an open connection.

    The one builder for every way a request is signed in (cookie or proxy
    header), so both hand the routes the same shape from the same code.
    """
    # The library comes from the database on every request; the cookie is
    # only a hint among the user's own memberships (Households 1a decision
    # 5, 2a design §2).
    library = resolve_memberships(db, user_id, _active_library_hint(request))
    return {
        "id": user_id,
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "token_version": row["token_version"],
        "language": row["language"],
        "theme": row["theme"] if row["theme"] in ("light", "dark") else None,
        "is_server_admin": bool(row["is_server_admin"]),
        **library,
    }


# --- Identity: the trusted proxy's header, else the session cookie ------------

# Fixed reason lines for a refused proxy sign-in (`Identity.refusal`): English
# plain text on `/api` and htmx, translated only in a stream's error frame. A
# navigation gets the notice page instead, which has the same two sentences: keep
# them word for word, so that they share one translation.
PROXY_REFUSAL_TEXT = {
    "unknown_user": N_("No Shelf account is linked to this sign-in. Ask an admin to create one."),
    "admin_not_allowed": N_("Server admins cannot sign in through the proxy on this server. Open Shelf directly to sign in."),
}


@dataclass(frozen=True)
class Identity:
    """Who a request is, and how that was decided. Returned by `identify`.

    - `user`: the resolved-user dict, or None (anonymous).
    - `via`: `"proxy"` (the trusted proxy's header), `"cookie"` (the session
      cookie), or None.
    - `refusal`: None, `"unknown_user"` or `"admin_not_allowed"` — a valid
      header naming someone who may not sign in by it. `user` is None then.
    - `proxy_peer`: proxy sign-in is on and the socket peer is the trusted
      proxy, whatever the header said. From such a peer the cookie is never
      read for identity.
    - `name`: the validated header value, when there was one.
    - `header_problem`: None, `"duplicated"` or `"malformed"` (anonymous).
    - `preview`: the header's raw content made safe to log or show
      (`proxy_trust.HeaderRead.preview`), or None when absent or not read.

    Later stages (logging a refusal, the refusal page) read `name`,
    `header_problem` and `preview` from here and never re-read the header.
    """

    user: dict | None
    via: str | None
    refusal: str | None = None
    proxy_peer: bool = False
    name: str | None = None
    header_problem: str | None = None
    preview: str | None = None


def from_proxy_peer(request: Request) -> bool:
    """True when proxy sign-in is on and this request's socket peer is the
    trusted proxy. Reads the scope, so it works on a prefix Auth skips."""
    return bool(request.scope.get("shelf.peer_trusted")) and proxy_trust.settings().enabled


def identify(request: Request) -> Identity:
    """Resolve who `request` is: the proxy's header, or the session cookie.

    From the trusted proxy (proxy sign-in on and `shelf.peer_trusted`), the
    header alone decides and the cookie is never read: no header, or a
    duplicated or malformed one, is anonymous. A valid header must name an
    existing `users` row (no account is created), and a server admin needs
    `SHELF_PROXY_AUTH_ADMINS`. From any other peer, or with the feature off,
    the header is never read and the cookie decides, as `get_current_user`.

    Never inserts, never updates, never logs.
    """
    if not from_proxy_peer(request):
        user = get_current_user(request)
        return Identity(user=user, via="cookie" if user else None)

    conf = proxy_trust.settings()
    read = proxy_trust.read_header(request, conf.header)
    if read.value is None:
        return Identity(user=None, via=None, proxy_peer=True,
                        header_problem=read.problem, preview=read.preview)

    def refused(reason: str) -> Identity:
        return Identity(user=None, via=None, refusal=reason, proxy_peer=True,
                        name=read.value, preview=read.preview)

    with get_db() as db:
        row = db.execute(
            "SELECT id, username, display_name, token_version, language, is_server_admin, managed "
            ", (SELECT value FROM user_settings WHERE user_id = users.id AND key = 'theme') AS theme "
            "FROM users WHERE username = ? COLLATE NOCASE",
            (read.value,),
        ).fetchone()
        if row is None or row["managed"]:
            # A managed reader answers exactly as an unknown name.
            return refused("unknown_user")
        if row["is_server_admin"] and not conf.admins:
            return refused("admin_not_allowed")
        user = _session_user(db, request, row["id"], row)
    return Identity(user=user, via="proxy", proxy_peer=True, name=read.value, preview=read.preview)


def should_refresh_token(request: Request, user: dict) -> str | None:
    """If the token is past half-life, return a fresh one minted from the resolved user."""
    token = read_cookie(request, "access_token")
    if not token:
        return None
    payload = decode_token(token)
    if not payload:
        return None
    exp = payload.get("exp", 0)
    iat = payload.get("iat", 0)
    now = time.time()
    half_life = (exp - iat) / 2
    if now > iat + half_life:
        return create_token(
            user["id"], user["username"], user["role"], user["display_name"], user["token_version"],
        )
    return None


def get_user_count() -> int:
    with get_db() as db:
        row = db.execute("SELECT COUNT(*) as cnt FROM users").fetchone()
        return row["cnt"] if row else 0


def require_role(minimum_role: str):
    """FastAPI dependency factory: the user's role in the ACTIVE library.

    "admin" is the library's owner (see ROLE_LEVELS). A user with no library
    has role None, which every level refuses.
    """
    min_level = ROLE_LEVELS[minimum_role]

    async def _dependency(request: Request):
        user = getattr(request.state, "user", None)
        if not user:
            _raise_auth_required(request)
        if ROLE_LEVELS.get(user["role"], 0) < min_level:
            _raise_insufficient_role(request)
        return user

    _dependency.gate = minimum_role
    return _dependency


def require_server_admin():
    """FastAPI dependency factory: the instance duties (Households 2a).

    Settings, accounts, integrations, backups and logs. Grants no access to
    any library's data; refuses exactly as `require_role` does.
    """

    async def _dependency(request: Request):
        user = getattr(request.state, "user", None)
        if not user:
            _raise_auth_required(request)
        if not user.get("is_server_admin"):
            _raise_insufficient_role(request, _ACCOUNT_REFUSAL)
        return user

    _dependency.gate = "server_admin"
    return _dependency


def is_stream_request(request: Request) -> bool:
    """Whether a refusal of this request must be a stream's error frame: a GET
    that accepts an event stream, under `/api/` but not `/api/v1`.

    The header alone is too wide. A role gate also refuses writes, and a
    refused write must never read as 200; an API client may accept event
    streams and still needs its status. The `/api/v1` rule is `main._is_v1`'s,
    written out because `main` imports this module. `Accept` is read first, so
    a request without it is asked nothing else.
    """
    if "text/event-stream" not in request.headers.get("accept", ""):
        return False
    if request.method != "GET":
        return False
    path = request.url.path
    return path.startswith("/api/") and path != "/api/v1" and not path.startswith("/api/v1/")


def stream_refusal(message: str) -> Response:
    """200 and one SSE error frame, the refusal an EventSource can show: it
    hides the status and the body of a 4xx from the page (G125)."""
    frame = f"data: {json.dumps({'type': 'error', 'message': message})}\n\n"
    return Response(frame, status_code=200, media_type="text/event-stream")


async def require_self(request: Request) -> None:
    """FastAPI dependency: refuse while the browser reads as a managed reader.

    For a route that mixes the signed-in person's own account with the scope
    user's state, so it would cross people while reading as (managed readers,
    impl plan T8): the per-login Hardcover push and streams, the one-shot
    archive import. A stream gets 200 and one SSE error frame, since an
    EventSource hides a 4xx (G125); anything else gets the push's
    `{"ok": False, "message": …}` shape.
    """
    if getattr(request.state, "reading_as", None) is None:
        return
    message = i18n.gettext("Switch back to yourself to do this.")
    if "text/event-stream" in request.headers.get("accept", ""):
        raise _ResponseException(stream_refusal(message))
    raise _ResponseException(JSONResponse({"ok": False, "message": message}, status_code=403))


# The person a page was drawn for (managed readers, triage codex-R3): `self`,
# or the managed reader's id while reading as one. A write sends it as the
# header (raw fetch, htmx) or the query word (a plain form, the archive link).
READING_AS_HEADER = "X-Shelf-Reading-As"
READING_AS_QUERY = "reading_as"


def reading_as_marker_matches(request: Request, reading_as: dict | None) -> bool:
    """False when a supplied reading-as word names someone other than the
    person this request resolved to: `self` with no reader, the reader's id
    with one. Absent words match. The header and the query word are each
    checked when present."""
    from app.services.guardians import parse_id
    words = [w for w in (request.headers.get(READING_AS_HEADER),
                         request.query_params.get(READING_AS_QUERY)) if w is not None]
    for word in words:
        if reading_as is None:
            if word != "self":
                return False
        elif parse_id(word) != reading_as["id"]:
            return False
    return True


# Whom and which library a page was drawn for: `library:person:reader`, the
# value of base.html's `shelf-page-owner` tag. Every htmx and `fetch` write of
# the page sends it as the header, and every stream names it in its address,
# since an EventSource sends no header. The magazine card's form also names it
# in its address: a redraw of that card hands on the first card's value.
PAGE_OWNER_HEADER = "X-Shelf-Page-Owner"
PAGE_OWNER_QUERY = "page_owner"


def page_owner(user: dict, reading_as: dict | None) -> str:
    """The page-owner value of the person and library a request resolved to."""
    return f"{user['household_id']}:{user['id']}:{reading_as['id'] if reading_as else ''}"


def page_owner_matches(request: Request, user: dict, reading_as: dict | None) -> bool:
    """False when a supplied page-owner value is not this request's own.

    Two people who act for themselves both send the reading-as word `self`, so
    that word cannot tell them apart. Absent values match: the API, Store Mode
    and a page opened before an upgrade send none. The value grants nothing."""
    own = page_owner(user, reading_as)
    return all(sent is None or sent == own
               for sent in (request.headers.get(PAGE_OWNER_HEADER),
                            request.query_params.get(PAGE_OWNER_QUERY)))


def reading_as_stale_page(request: Request) -> Response:
    """409 notice page for a navigation drawn for someone else: a plain form
    or a link that carried a `reading_as=` word the request no longer
    resolves to (diff triage claude-m2, codex-B1). It does not say "reload":
    a reload of a refused POST sends it again. Nothing was written."""
    return request.app.state.templates.TemplateResponse(
        request, "reading_as_stale.html", {}, status_code=409)


async def require_reading_as_match(request: Request) -> None:
    """FastAPI dependency: refuse a safe-method route whose `reading_as=`
    word names someone other than the person this request resolved to.

    For a GET whose answer outlives the page, the archive download (diff
    triage codex-B1): a window still drawn for one person must not carry
    away another's history. No word behaves as before. The middleware's
    own check stays on unsafe methods only.
    """
    if reading_as_marker_matches(request, getattr(request.state, "reading_as", None)):
        return
    raise _ResponseException(reading_as_stale_page(request))


def may_set_notify_url(user: dict | None) -> bool:
    """Whether `user` may save or test their own notify URL (Households 2b, D17).

    True when any of their libraries — not only the active one — makes them an
    owner or a member. A viewer has no event that involves them (they cannot
    lend), and this keeps the outbound-POST surface to the people Dan named.
    Read from the memberships resolved on this request, so a change takes
    effect on the next one (G120).
    """
    return any(h.get("role") in ("owner", "member") for h in (user or {}).get("households") or ())


def require_settings_access():
    """FastAPI dependency factory: the Settings page itself.

    Admits a server admin or the active library's owner. Each card then
    renders for the capability its own routes demand (decision D11); this
    gate only decides who may open the page.
    """

    async def _dependency(request: Request):
        user = getattr(request.state, "user", None)
        if not user:
            _raise_auth_required(request)
        if not (user.get("is_server_admin") or user.get("role") == "admin"):
            _raise_insufficient_role(request)
        return user

    _dependency.gate = "either"
    return _dependency


def auth_required_response(request: Request) -> Response:
    """The expired-session answer: 401 with `HX-Redirect: /login` for htmx,
    401 JSON for `/api/v1/`, 401 `Unauthorized` for the rest of `/api/`,
    otherwise a 303 to `/login`.

    One builder for its three callers: `AuthMiddleware` (htmx requests only), a
    dependency that finds no user, and the `live_user.UserGone` handler in
    `app/main.py` (a user deleted mid-request).
    """
    if request.headers.get("HX-Request"):
        resp = HTMLResponse(status_code=401)
        resp.headers["HX-Redirect"] = "/login"
        return resp
    if request.url.path.startswith("/api/v1/"):
        return JSONResponse({"error": "unauthorized", "ok": False, "message": "Unauthorized"},  # i18n: ok — API error for programs
                            status_code=401, headers={"WWW-Authenticate": "Bearer"})
    if request.url.path.startswith("/api/"):
        return HTMLResponse("Unauthorized", status_code=401)
    return RedirectResponse(url="/login", status_code=303)


def _raise_auth_required(request: Request):
    """Raise appropriate response for unauthenticated requests."""
    raise _ResponseException(auth_required_response(request))


# What the page that opens after a refused press says. The first is also in
# app.js, for the senders that keep their page: keep the two word for word.
_ROLE_REFUSAL = N_("Your role in this library no longer allows this. Nothing was changed.")
_ACCOUNT_REFUSAL = N_("Your account no longer allows this. Nothing was changed.")


def _opens_a_page(request: Request) -> bool:
    """Whether the browser shows the answer as a new page: a plain form or a link.
    Only those ask for text/html. A script that asks for it too is known by its
    `Sec-Fetch-Mode`, which a browser leaves out over plain HTTP."""
    return ("text/html" in request.headers.get("accept", "")
            and request.headers.get("sec-fetch-mode", "navigate") == "navigate")


def _raise_insufficient_role(request: Request, why: str = _ROLE_REFUSAL):
    """Raise the refusal of a role or server-admin gate, on every branch: an
    error frame for a stream (`is_stream_request`), 403 with `HX-Redirect` for
    htmx, 403 JSON under `/api/v1`, otherwise a 303 to `/browse`. Under any other
    `/api/` path a plain form or a link gets a 303 to Home, and everything else
    403 `Forbidden`, which app.js knows by that word (`refusalSentence`). The page
    that follows a refused change says `why`."""
    if is_stream_request(request):
        raise _ResponseException(stream_refusal(i18n.gettext(
            "You no longer have access here. Shelf refused this request.")))
    if request.headers.get("HX-Request"):
        resp = HTMLResponse(status_code=403)
        resp.headers["HX-Redirect"] = "/login"
        next_page.say(request, resp, i18n.gettext(why), refused=True)
        raise _ResponseException(resp)
    if request.url.path.startswith("/api/v1/"):
        raise _ResponseException(JSONResponse(
            {"error": "forbidden", "ok": False, "message": "Forbidden"},  # i18n: ok — API error for programs
            status_code=403))
    under_api = request.url.path.startswith("/api/")
    if under_api and not _opens_a_page(request):
        raise _ResponseException(HTMLResponse("Forbidden", status_code=403))
    # A fixed address, never one from the request. /login leads on to Home, as for htmx.
    resp = RedirectResponse(url="/login" if under_api else "/browse", status_code=303)
    if under_api or request.method == "POST":
        next_page.say(request, resp, i18n.gettext(why), refused=True)
    raise _ResponseException(resp)


class _ResponseException(Exception):
    """Wraps a Response so FastAPI's dependency system can return it."""
    def __init__(self, response: Response):
        self.response = response
