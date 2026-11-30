import logging
import sqlite3

from fastapi import APIRouter, Form, Request, Depends
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.auth import (
    TOKEN_VERSION_HIGH_WATER,
    hash_password, verify_password, create_token,
    set_auth_cookie, clear_auth_cookie, get_user_count,
    require_role,
)
from app import features, i18n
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


@router.get("/login")
async def login_page(request: Request):
    user = getattr(request.state, "user", None)
    if user:
        return RedirectResponse(url="/", status_code=303)
    templates = request.app.state.templates
    return templates.TemplateResponse(request, "login.html", {"error": None})


def _log_name(username: str) -> str:
    """A submitted username, made safe to write to the log.

    Capped at 64 characters and passed through repr(), which escapes CR/LF and
    other control characters and supplies the quotes.
    """
    out = repr(username[:64])
    return out + " (truncated)" if len(username) > 64 else out


@router.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    templates = request.app.state.templates
    with get_db() as db:
        user = db.execute(
            "SELECT id, username, password, role, display_name, token_version FROM users WHERE username = ?",
            (username,),
        ).fetchone()

    if not user:
        # One bcrypt verification on both known and unknown username paths.
        await run_in_threadpool(verify_password, "dummy", _DUMMY_PASSWORD_HASH)
        logger.warning("Failed login attempt for username=%s from %s", _log_name(username), get_client_ip(request))
        return templates.TemplateResponse(
            request, "login.html",
            {"error": i18n.gettext("Invalid username or password")},
            status_code=401,
        )
    if not await run_in_threadpool(verify_password, password, user["password"]):
        logger.warning("Failed login attempt for username=%s from %s", _log_name(username), get_client_ip(request))
        return templates.TemplateResponse(
            request, "login.html",
            {"error": i18n.gettext("Invalid username or password")},
            status_code=401,
        )

    token = create_token(user["id"], user["username"], user["role"], user["display_name"], user["token_version"])
    response = RedirectResponse(url="/", status_code=303)
    set_auth_cookie(request, response, token)
    logger.info("User %s logged in from %s", _log_name(username), get_client_ip(request))
    return response


@router.post("/logout")
async def logout():
    response = RedirectResponse(url="/login", status_code=303)
    clear_auth_cookie(response)
    return response


# --- Setup wizard (only works when no users exist) ---


def _setup_page(request: Request, error: str | None, profile: str = "standard"):
    """Render the setup form, keeping the submitted profile selected.

    The profile list comes from the route context, not a Jinja global (G92).
    """
    return request.app.state.templates.TemplateResponse(request, "setup.html", {
        "error": error,
        "profiles": features.profile_choices(),
        "selected_profile": profile if profile in features.PROFILES else "standard",
    })



# users.role → household_members.role (Households 1a). Nothing reads the
# membership role until 14; it is written so 14 inherits the right value.
_MEMBER_ROLE = {"admin": "owner", "editor": "member", "viewer": "viewer"}


def _add_membership(db, user_id: int, household_id: int, role: str) -> None:
    db.execute(
        "INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, ?)",
        (household_id, user_id, _MEMBER_ROLE[role]),
    )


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
):
    if get_user_count() > 0:
        return RedirectResponse(url="/login", status_code=303)

    username = username.strip()
    display_name = display_name.strip() or username

    if len(password) < 8:
        return _setup_page(request, i18n.gettext("Password must be at least 8 characters"), profile)
    if password != password_confirm:
        return _setup_page(request, i18n.gettext("Passwords do not match"), profile)
    if not username or len(username) < 2:
        return _setup_page(request, i18n.gettext("Username must be at least 2 characters"), profile)
    if profile not in features.PROFILES:
        return _setup_page(request, i18n.gettext("Choose how much of Shelf to start with"))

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
            "INSERT INTO users (username, password, display_name, role) VALUES (?, ?, ?, 'admin')",
            (username, hashed, display_name),
        )
        # The first user owns the first library, in the same transaction.
        _add_membership(db, cur.lastrowid, 1, "admin")
        # Same transaction as the admin row: no install holds an admin and
        # half a profile (G118). No logging in here (G3).
        features.apply_profile(db, profile)
        user = db.execute("SELECT id, username, role, display_name, token_version FROM users WHERE username = ?", (username,)).fetchone()

    token = create_token(user["id"], user["username"], user["role"], user["display_name"], user["token_version"])
    response = RedirectResponse(url="/", status_code=303)
    set_auth_cookie(request, response, token)
    logger.info("Setup completed: admin user %s created", _log_name(username))
    return response


# --- User management (admin only) ---


@router.get("/api/users")
async def list_users(request: Request, _=Depends(require_role("admin"))):
    with get_db() as db:
        users = db.execute(
            "SELECT id, username, display_name, role, created_at FROM users ORDER BY created_at"
        ).fetchall()
    return [dict(u) for u in users]


@router.post("/api/users")
async def create_user(
    request: Request,
    username: str = Form(...),
    display_name: str = Form(""),
    password: str = Form(...),
    role: str = Form("viewer"),
    _=Depends(require_role("admin")),
):
    username = username.strip()
    display_name = display_name.strip() or username
    if role not in ("admin", "editor", "viewer"):
        return {"ok": False, "message": i18n.gettext("Invalid role")}
    if len(password) < 8:
        return {"ok": False, "message": i18n.gettext("Password must be at least 8 characters")}
    if not username or len(username) < 2:
        return {"ok": False, "message": i18n.gettext("Username must be at least 2 characters")}

    hashed = await run_in_threadpool(hash_password, password)
    try:
        with get_db() as db:
            cur = db.execute(
                "INSERT INTO users (username, password, display_name, role) VALUES (?, ?, ?, ?)",
                (username, hashed, display_name, role),
            )
            # Into the creating admin's library (Households 1a).
            _add_membership(db, cur.lastrowid, request.state.user["household_id"], role)
    except sqlite3.IntegrityError:
        logger.warning("Failed to create user '%s': username already exists", username)
        return {"ok": False, "message": i18n.gettext("Username already exists")}

    logger.info("User '%s' created with role '%s'", username, role)
    return {"ok": True, "message": i18n.gettext("User '%(name)s' created") % {"name": username}}


@router.post("/api/users/{user_id}/role")
async def update_user_role(
    request: Request,
    user_id: int,
    role: str = Form(...),
    _=Depends(require_role("admin")),
):
    if role not in ("admin", "editor", "viewer"):
        return {"ok": False, "message": i18n.gettext("Invalid role")}

    current_user = request.state.user
    with get_db() as db:
        target = db.execute("SELECT id, role FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            return {"ok": False, "message": i18n.gettext("User not found")}

        # Prevent demoting the last admin
        if target["role"] == "admin" and role != "admin":
            admin_count = db.execute("SELECT COUNT(*) as cnt FROM users WHERE role = 'admin'").fetchone()["cnt"]
            if admin_count <= 1:
                return {"ok": False, "message": i18n.gettext("Cannot demote the last admin")}

        db.execute(
            "UPDATE users SET role = ?, token_version = token_version + 1, updated_at = datetime('now') WHERE id = ?",
            (role, user_id),
        )
        # The two roles stay in step until 14 splits them (decision 17).
        db.execute(
            "UPDATE household_members SET role = ? WHERE user_id = ?",
            (_MEMBER_ROLE[role], user_id),
        )

    logger.info("User id=%d role changed to '%s' by user '%s'", user_id, role, current_user["username"])
    return {"ok": True, "message": i18n.gettext("Role updated — user's sessions have been invalidated")}


@router.post("/api/users/{user_id}/password")
async def reset_user_password(
    request: Request,
    user_id: int,
    password: str = Form(...),
    _=Depends(require_role("admin")),
):
    if len(password) < 8:
        return {"ok": False, "message": i18n.gettext("Password must be at least 8 characters")}

    hashed = await run_in_threadpool(hash_password, password)
    with get_db() as db:
        target = db.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            return {"ok": False, "message": i18n.gettext("User not found")}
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
    if len(new_password) < 8:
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


@router.delete("/api/users/{user_id}")
async def delete_user(request: Request, user_id: int, _=Depends(require_role("admin"))):
    current_user = request.state.user
    if current_user["id"] == user_id:
        return {"ok": False, "message": i18n.gettext("Cannot delete your own account")}

    with get_db() as db:
        target = db.execute("SELECT id, role, token_version FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            return {"ok": False, "message": i18n.gettext("User not found")}

        if target["role"] == "admin":
            admin_count = db.execute("SELECT COUNT(*) as cnt FROM users WHERE role = 'admin'").fetchone()["cnt"]
            if admin_count <= 1:
                return {"ok": False, "message": i18n.gettext("Cannot delete the last admin")}

        # A restore must outrank this user's sessions too, after the row is gone.
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
            "value = MAX(CAST(value AS INTEGER), CAST(excluded.value AS INTEGER))",
            (TOKEN_VERSION_HIGH_WATER, str(target["token_version"])),
        )
        db.execute("DELETE FROM users WHERE id = ?", (user_id,))

    logger.info("User id=%d deleted by admin '%s'", user_id, current_user["username"])
    return {"ok": True, "message": i18n.gettext("User deleted")}