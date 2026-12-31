import logging
import sqlite3

from fastapi import APIRouter, Form, Request, Response, Depends
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.row_ids import RowId, StoredInt
from app.auth import (
    PASSWORD_MIN, TOKEN_VERSION_HIGH_WATER,
    hash_password, verify_password, create_token,
    set_auth_cookie, clear_auth_cookie, clear_reading_as_cookie, get_user_count, from_proxy_peer,
    require_role, require_server_admin)
from app import features, i18n, next_page, sign_in_return
from app.services import membership, update_check
from app.config import get_client_ip
from app.database import get_db

logger = logging.getLogger(__name__)

# Unknown usernames must do the same one bcrypt verification as known usernames
# without generating a fresh salt/hash on every request. The hash is created
# once at process start; the fixed plaintext is deliberately not a valid
# account credential and only exists to equalise the password-check work factor.
_DUMMY_PASSWORD_HASH = hash_password("dummy")

router = APIRouter()


# --- Public pages ---


def _from_proxy(request: Request) -> bool:
    """True when the trusted proxy signs users in for this request. Falls back
    to the scope for a path AuthMiddleware did not annotate."""
    flag = getattr(request.state, "proxy_peer", None)
    return from_proxy_peer(request) if flag is None else bool(flag)


def proxy_handled_page(request: Request, status_code: int):
    """The login page with no form: the proxy owns sign-in (T9).

    Also the no-header answer of `/join/` (D11), which adds its own headers.
    """
    return request.app.state.templates.TemplateResponse(
        request, "login.html", {"error": None, "proxy_handled": True},
        status_code=status_code)


def rate_limited(request: Request) -> int | None:
    """The seconds to wait when this sign-in came through a full bucket, else None.

    `RateLimitMiddleware` sets `request.state.rate_limited` on a `POST` to
    `/login`, `/setup` or `/join/…` over the limit, then calls the route. The
    route checks it before any user lookup or bcrypt work and renders its own
    page at 429 with `Retry-After`. A route that forgets is still refused by
    the middleware's guard; this keeps the form and says how long to wait.
    """
    return getattr(request.state, "rate_limited", None)


def _rate_limited_error(n: int) -> str:
    # Translated at call time (G154); gettext takes no format keywords.
    return i18n.gettext("Too many attempts — try again in %(n)s s") % {"n": n}


def _landing(next_word: str) -> str:
    """Where a sign-in ends. `next` is a word `sign_in_return` knows, never an address."""
    return sign_in_return.landing(next_word) or "/"


def _login_form(request: Request, next_word: str, error: str | None = None,
                status_code: int = 200):
    """The sign-in form. It keeps an accepted `next` word for the following attempt."""
    accepted = sign_in_return.word_for(_landing(next_word)) or ""
    return request.app.state.templates.TemplateResponse(
        request, "login.html",
        {"error": error, "refused": status_code == 401, "next_word": accepted},
        status_code=status_code)


@router.get("/login")
async def login_page(request: Request):
    next_word = request.query_params.get("next", "")
    user = getattr(request.state, "user", None)
    if user:
        return RedirectResponse(url=_landing(next_word), status_code=303)
    if _from_proxy(request):
        # ?local=1 changes nothing here: through the proxy it is this message.
        return proxy_handled_page(request, 200)
    return _login_form(request, next_word)


def _log_name(username: str) -> str:
    """A submitted username, made safe to write to the log.

    Capped at 64 characters and passed through repr(), which escapes CR/LF and
    other control characters and supplies the quotes.
    """
    out = repr(username[:64])
    return out + " (truncated)" if len(username) > 64 else out


@router.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...),
                next_word: str = Form("", alias="next")):
    wait = rate_limited(request)
    if wait:
        # First, above the proxy early-out: no lookup, no bcrypt (design §4).
        if _from_proxy(request):
            response = proxy_handled_page(request, 429)
        else:
            response = _login_form(request, next_word, _rate_limited_error(wait), 429)
        response.headers["Retry-After"] = str(wait)
        return response
    if _from_proxy(request):
        # Before the user lookup and the bcrypt work.
        return proxy_handled_page(request, 403)
    with get_db() as db:
        user = db.execute(
            "SELECT id, username, password, role, display_name, token_version, managed "
            "FROM users WHERE username = ?",
            (username,),
        ).fetchone()

    if not user or user["managed"]:
        # One bcrypt verification on both known and unknown username paths.
        # A managed reader has no sign-in: it answers as an unknown name,
        # before its own hash is ever checked.
        await run_in_threadpool(verify_password, "dummy", _DUMMY_PASSWORD_HASH)
        logger.warning("Failed login attempt for username=%s from %s", _log_name(username), get_client_ip(request))
        return _login_form(
            request, next_word, i18n.gettext("Invalid username or password"), 401)
    if not await run_in_threadpool(verify_password, password, user["password"]):
        logger.warning("Failed login attempt for username=%s from %s", _log_name(username), get_client_ip(request))
        return _login_form(
            request, next_word, i18n.gettext("Invalid username or password"), 401)

    token = create_token(user["id"], user["username"], user["role"], user["display_name"], user["token_version"])
    response = RedirectResponse(url=_landing(next_word), status_code=303)
    set_auth_cookie(request, response, token)
    # A new sign-in starts as yourself: a reading-as cookie left by the last
    # person on this browser never carries over (managed readers, triage R3).
    clear_reading_as_cookie(request, response)
    next_page.forget(request, response)
    logger.info("User %s logged in from %s", _log_name(username), get_client_ip(request))
    return response


@router.post("/logout")
async def logout(request: Request):
    if getattr(request.state, "auth_via", None) == "proxy":
        # A header identity has no session to end here; the same cookie list
        # as the cookie path, so a leftover session cookie is still cleared.
        # No user context on the notice, like the other two notice sites.
        request.state.user = None
        response = request.app.state.templates.TemplateResponse(
            request, "proxy_notice.html", {"kind": "signed_out", "name": None})
    else:
        # signed_out=1 makes the login page clear this device's Store data
        # (static/js/signed-out.js). An ordinary visit to /login must not.
        response = RedirectResponse(url="/login?signed_out=1", status_code=303)
    clear_auth_cookie(response)
    clear_reading_as_cookie(request, response)
    next_page.forget(request, response)
    return response


# --- Setup wizard (only works when no users exist) ---


def _setup_page(request: Request, error: str | None, profile: str = "standard",
                library_name: str = "", retry_after: int | None = None, *,
                username: str = "", display_name: str = "", updates_on: bool = False,
                bad_field: str = ""):
    """Render the setup form, keeping what was submitted except the passwords.

    `bad_field` is the name of the input the error is about, marked invalid.

    Every error call passes both names and the update check's tick. A display name equal to the username
    shows as blank, because the route fills a blank one from the username.
    The profile list comes from the route context, not a Jinja global (G92).
    With `retry_after` the page answers 429 with `Retry-After`; else 200.
    """
    response = request.app.state.templates.TemplateResponse(request, "setup.html", {
        "error": error,
        "bad_field": bad_field,
        "profiles": features.profile_choices(),
        "selected_profile": profile if profile in features.PROFILES else "standard",
        "library_name": library_name,
        "username": username,
        "display_name": display_name,
        "updates_on": updates_on,
    }, status_code=429 if retry_after else 200)
    if retry_after:
        response.headers["Retry-After"] = str(retry_after)
    return response



@router.get("/setup")
async def setup_page(request: Request):
    if get_user_count() > 0:
        return RedirectResponse(url="/login", status_code=303)
    return _setup_page(request, None)


@router.post("/setup")
async def setup(
    request: Request,
    username: str = Form(...),
    display_name: str = Form(""),
    password: str = Form(...),
    password_confirm: str = Form(...),
    # Absent means Standard: an old cached form or a script posting the four
    # account fields gets the default, not a refusal.
    profile: str = Form("standard"),
    # Absent or blank means "Library" (D12): the name household 1 already has.
    library_name: str = Form(""),
    # The update check. Absent means off: only the ticked box sends its "1".
    updates: str = Form(""),
):
    if get_user_count() > 0:
        return RedirectResponse(url="/login", status_code=303)
    updates_on = updates == "1"
    wait = rate_limited(request)
    if wait:
        # After the configured-server check (R8), before the bcrypt work.
        return _setup_page(request, _rate_limited_error(wait), profile,
                           library_name.strip()[:100], retry_after=wait,
                           username=username.strip(), display_name=display_name.strip(),
                           updates_on=updates_on)

    username = username.strip()
    display_name = display_name.strip() or username
    library_name = library_name.strip()

    if len(password) < PASSWORD_MIN:
        return _setup_page(request, i18n.gettext("Password must be at least 8 characters"), profile, library_name,
                           username=username, display_name=display_name, updates_on=updates_on,
                           bad_field="password")
    if password != password_confirm:
        return _setup_page(request, i18n.gettext("Passwords do not match"), profile, library_name,
                           username=username, display_name=display_name, updates_on=updates_on,
                           bad_field="password_confirm")
    if not username or len(username) < 2:
        return _setup_page(request, i18n.gettext("Username must be at least 2 characters"), profile, library_name,
                           username=username, display_name=display_name, updates_on=updates_on,
                           bad_field="username")
    if profile not in features.PROFILES:
        return _setup_page(request, i18n.gettext("Choose how much of Shelf to start with"), library_name=library_name,
                           username=username, display_name=display_name, updates_on=updates_on)
    if len(library_name) > 100:
        return _setup_page(request, i18n.gettext("A library name is 1 to %(max)s characters.") % {"max": 100},
                           profile, library_name[:100],
                           username=username, display_name=display_name, updates_on=updates_on,
                           bad_field="library_name")

    # bcrypt never runs while a write transaction is open.
    hashed = await run_in_threadpool(hash_password, password)
    with get_db() as db:
        # The initial get_user_count() is only a fast path. Serialize the
        # authoritative "still no users?" decision with the insert so two
        # concurrent first-run requests cannot both create an administrator.
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return RedirectResponse(url="/login", status_code=303)
        cur = db.execute(
            "INSERT INTO users (username, password, display_name, role, is_server_admin) "
            "VALUES (?, ?, ?, 'admin', 1)",
            (username, hashed, display_name),
        )
        # The first user owns the first library, in the same transaction.
        membership.add_member(db, 1, cur.lastrowid, "owner")
        if library_name:
            membership.rename_household(db, 1, library_name)
        # Same transaction as the admin row: no install holds an admin and
        # half a profile (G118). No logging in here (G3).
        features.apply_profile(db, profile)
        if updates_on:
            update_check.set_enabled(db, True)
        user = db.execute("SELECT id, username, role, display_name, token_version FROM users WHERE username = ?", (username,)).fetchone()

    token = create_token(user["id"], user["username"], user["role"], user["display_name"], user["token_version"])
    response = RedirectResponse(url="/", status_code=303)
    set_auth_cookie(request, response, token)
    logger.info("Setup completed: admin user %s created", _log_name(username))
    return response


# --- User management (admin only) ---


@router.get("/api/users")
async def list_users(request: Request, _=Depends(require_server_admin())):
    """Every account with its server-admin flag and its memberships."""
    with get_db() as db:
        users = [dict(u) for u in db.execute(
            "SELECT id, username, display_name, role, is_server_admin, managed, created_at "
            "FROM users ORDER BY created_at"
        ).fetchall()]
        by_user: dict[int, list[dict]] = {}
        for m in db.execute(
            "SELECT m.user_id, m.household_id, h.name, m.role "
            "FROM household_members m JOIN households h ON h.id = m.household_id "
            "ORDER BY m.household_id"
        ).fetchall():
            by_user.setdefault(m["user_id"], []).append(
                {"household_id": m["household_id"], "name": m["name"], "role": m["role"]})
    for u in users:
        u["is_server_admin"] = bool(u["is_server_admin"])
        u["managed"] = bool(u["managed"])
        u["memberships"] = by_user.get(u["id"], [])
    return users


@router.post("/api/users")
async def create_user(
    request: Request,
    username: str = Form(...),
    display_name: str = Form(""),
    password: str = Form(...),
    role: str = Form("viewer"),
    household_id: StoredInt | None = Form(None),
    _=Depends(require_server_admin()),
):
    username = username.strip()
    display_name = display_name.strip() or username
    if role not in membership.ROLES:
        return {"ok": False, "message": i18n.gettext("Invalid role")}
    if len(password) < PASSWORD_MIN:
        return {"ok": False, "message": i18n.gettext("Password must be at least 8 characters")}
    if not username or len(username) < 2:
        return {"ok": False, "message": i18n.gettext("Username must be at least 2 characters")}
    if household_id is None:
        household_id = request.state.user["household_id"]

    hashed = await run_in_threadpool(hash_password, password)
    taken = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: above any read
        # The library is checked inside the transaction, before the insert, so
        # a bad id is not reported as a taken username.
        if db.execute("SELECT 1 FROM households WHERE id = ?", (household_id,)).fetchone() is None:
            return {"ok": False, "message": i18n.gettext("Library not found")}
        try:
            cur = db.execute(
                "INSERT INTO users (username, password, display_name, role, is_server_admin) "
                "VALUES (?, ?, ?, ?, 0)",
                (username, hashed, display_name, membership.MEMBER_TO_GATE[role]),
            )
        except sqlite3.IntegrityError:
            # Nothing was written. Roll back now and log only once the
            # connection is closed: the log handler writes through its own
            # connection, which would wait on this one's lock (G3).
            db.rollback()
            taken = True
        if not taken:
            membership.add_member(db, household_id, cur.lastrowid, role)
    if taken:
        logger.warning("Failed to create user '%s': username already exists", username)
        return {"ok": False, "message": i18n.gettext("Username already exists")}

    logger.info("User '%s' created in library %d as '%s'", username, household_id, role)
    return {"ok": True, "message": i18n.gettext("User '%(name)s' created") % {"name": username}}


@router.post("/api/users/{user_id}/server-admin")
async def set_user_server_admin(
    request: Request,
    user_id: RowId,
    server_admin: str = Form(...),
    _=Depends(require_server_admin()),
):
    flag = server_admin.strip().lower() in ("1", "true", "on", "yes")
    actor = request.state.user
    new_tv = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: the guard reads, then writes
        try:
            changed = membership.set_server_admin(db, user_id, flag)
        except (membership.NotAMember, membership.ManagedUser):
            # A managed reader can never hold the flag: answered as an unknown id.
            return {"ok": False, "message": i18n.gettext("User not found")}
        except membership.LastServerAdmin:
            return {"ok": False, "message": i18n.gettext("Cannot demote the last admin")}
        if changed:
            # The session carries no admin claim (it resolves from the row), but a
            # change of standing ends the account's sessions. A no-op ends none.
            db.execute(
                "UPDATE users SET token_version = token_version + 1 WHERE id = ?", (user_id,))
            if user_id == actor["id"]:
                new_tv = db.execute(
                    "SELECT token_version FROM users WHERE id = ?", (user_id,)).fetchone()[0]

    if not changed:
        return {"ok": True, "message": i18n.gettext("No change")}
    logger.info("User id=%d server admin set to %s by user '%s'",
                user_id, flag, actor["username"])
    if new_tv is None:
        return {"ok": True, "message": i18n.gettext("Updated — user's sessions have been invalidated")}
    # A server admin dropped their own flag (only a server admin reaches this
    # route, so self can only be a demotion). Their other sessions end; this
    # one is re-issued at the new version, as a password change does. The page
    # they are on was rendered for a server admin, so the answer tells the UI
    # to leave it rather than reload a Users list it can no longer read.
    resp = JSONResponse({"ok": True, "reload": True, "message": i18n.gettext(
        "Updated — user's sessions have been invalidated")})
    set_auth_cookie(request, resp, create_token(
        actor["id"], actor["username"], actor["role"], actor.get("display_name"), new_tv))
    return resp


@router.post("/api/users/{user_id}/password")
async def reset_user_password(
    request: Request,
    user_id: RowId,
    password: str = Form(...),
    _=Depends(require_server_admin()),
):
    if len(password) < PASSWORD_MIN:
        return {"ok": False, "message": i18n.gettext("Password must be at least 8 characters")}

    hashed = await run_in_threadpool(hash_password, password)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: the guard reads, then writes
        target = db.execute("SELECT id, managed FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            return {"ok": False, "message": i18n.gettext("User not found")}
        if target["managed"]:
            # A reader gets a password only by promotion (managed readers, design §1).
            return {"ok": False, "message": i18n.gettext(
                "A reader has no sign-in. Promote it from the library's Readers list.")}
        db.execute(
            "UPDATE users SET password = ?, token_version = token_version + 1, updated_at = datetime('now') WHERE id = ?",
            (hashed, user_id),
        )

    logger.info("Password reset for user id=%d by admin", user_id)
    return {"ok": True, "message": i18n.gettext("Password updated — user's sessions have been invalidated")}


@router.post("/api/account/password")
async def change_own_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    _=Depends(require_role("viewer")),
):
    """Any authenticated user can change their own password."""
    user = request.state.user
    if len(new_password) < PASSWORD_MIN:
        return {"ok": False, "message": i18n.gettext("New password must be at least 8 characters")}

    with get_db() as db:
        row = db.execute("SELECT password FROM users WHERE id = ?", (user["id"],)).fetchone()
    if not row or not await run_in_threadpool(verify_password, current_password, row["password"]):
        logger.warning("Failed password change attempt for user '%s'", user["username"])
        return {"ok": False, "message": i18n.gettext("Current password is incorrect")}
    stored_hash = row["password"]
    new_hash = await run_in_threadpool(hash_password, new_password)
    with get_db() as db:
        # Matching the hash that was verified refuses a password changed in between (G18).
        cursor = db.execute(
            "UPDATE users SET password = ?, token_version = token_version + 1, updated_at = datetime('now') "
            "WHERE id = ? AND password = ?",
            (new_hash, user["id"], stored_hash),
        )
        new_tv = None
        if cursor.rowcount:
            new_tv = db.execute("SELECT token_version FROM users WHERE id = ?", (user["id"],)).fetchone()["token_version"]
    if new_tv is None:
        logger.warning("Failed password change attempt for user '%s'", user["username"])
        return {"ok": False, "message": i18n.gettext("Current password is incorrect")}

    logger.info("User '%s' changed their password", user["username"])
    # Issue a new token with updated version so the user stays logged in
    new_token = create_token(user["id"], user["username"], user["role"], user.get("display_name"), new_tv)
    from fastapi.responses import JSONResponse
    resp = JSONResponse({"ok": True, "message": i18n.gettext("Password changed")})
    set_auth_cookie(request, resp, new_token)
    return resp


@router.post("/api/account/display-name")
async def change_display_name(
    request: Request,
    display_name: str = Form(...),
    _=Depends(require_role("viewer")),
):
    """Any authenticated user can update their own display name."""
    user = request.state.user
    display_name = display_name.strip()
    if not display_name:
        return {"ok": False, "message": i18n.gettext("Display name cannot be empty")}

    with get_db() as db:
        db.execute(
            "UPDATE users SET display_name = ?, updated_at = datetime('now') WHERE id = ?",
            (display_name, user["id"]),
        )

    # The display-name update does not bump the version, so the resolved one is current (G10).
    token = create_token(user["id"], user["username"], user["role"], display_name, user["token_version"])
    from fastapi.responses import JSONResponse
    resp = JSONResponse({"ok": True, "message": i18n.gettext("Display name updated"), "display_name": display_name})
    set_auth_cookie(request, resp, token)
    return resp


@router.post("/api/account/language")
async def change_language(
    request: Request,
    language: str = Form(""),
    _=Depends(require_role("viewer")),
):
    """Any authenticated user picks their UI language; "" follows the browser."""
    if language and language not in i18n.SUPPORTED:
        return {"ok": False, "message": i18n.gettext("Unknown language")}
    with get_db() as db:
        db.execute(
            "UPDATE users SET language = ?, updated_at = datetime('now') WHERE id = ?",
            (language or None, request.state.user["id"]),
        )
    return {"ok": True}


@router.post("/api/page-check")
async def page_check(_=Depends(require_role("viewer"))):
    """Whether a write from this page would be accepted now; writes nothing.

    `AuthMiddleware` compares the page's owner on every write, so a page of
    another person or library has its 409 before this runs, and a signed-out
    one its redirect to the sign-in page.
    """
    return Response(status_code=204)


@router.delete("/api/users/{user_id}")
async def delete_user(request: Request, user_id: RowId, _=Depends(require_server_admin())):
    current_user = request.state.user
    if current_user["id"] == user_id:
        return {"ok": False, "message": i18n.gettext("Cannot delete your own account")}

    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: the guards read, then write
        try:
            # A restore must outrank this user's sessions too, after the row is
            # gone: the service writes the high-water mark in this transaction.
            row = db.execute("SELECT managed FROM users WHERE id = ?", (user_id,)).fetchone()
            was_managed = bool(row and row[0])
            membership.delete_user(db, user_id, high_water_key=TOKEN_VERSION_HIGH_WATER)
        except membership.NotAMember:
            return {"ok": False, "message": i18n.gettext("User not found")}
        except membership.LastServerAdmin:
            return {"ok": False, "message": i18n.gettext("Cannot delete the last admin")}
        except membership.LastOwner as e:
            return {"ok": False, "message": i18n.gettext(
                "Cannot delete the last owner of the library “%(name)s”") % {"name": e.household_name}}

    logger.info("User id=%d deleted by admin '%s'", user_id, current_user["username"])
    if not was_managed:
        return {"ok": True, "message": i18n.gettext("User deleted")}
    # A managed reader may be the one this page is drawn as: the banner and the
    # switcher row name a user that is gone, so the UI reloads and the cookie goes.
    resp = JSONResponse({"ok": True, "reload": True, "message": i18n.gettext("User deleted")})
    reading_as = getattr(request.state, "reading_as", None)
    if reading_as and reading_as["id"] == user_id:
        clear_reading_as_cookie(request, resp)
    return resp