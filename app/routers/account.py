"""The Account page (Households personal state, decision D15).

`GET /account` holds the sections that used to live in the account menu's
modal: Profile, Password and API tokens. Those forms post to the existing
`/api/account/*` and `/api/tokens` routes in `auth_routes.py` and
`api_tokens.py`.

The personal Hardcover account (T11, decisions D12 and D16) is owned here:
`POST /api/account/hardcover` saves or clears the caller's own token, and
`POST /api/account/hardcover-test` checks one against Hardcover (refused
while the Hardcover feature is off, like the instance Test; saving stays
open, as on the Settings cards, so a reader can set up ahead). Neither
route ever returns or logs the token (G76). Per-account Hardcover work
(sync, push, import, export) uses the caller's effective token
(`user_settings.effective_hardcover_token`); the instance token stays the
metadata token on the server admin's Integrations card.

The personal notify URL (T12, decisions D17 and D18): `POST
/api/account/notify` saves or clears the caller's own URL and format, and
`POST /api/account/notify-test` sends the fixed test message to it. Both are
gated `require_role("viewer")` at the route, so the gate census keeps one
vocabulary, plus `auth.may_set_notify_url` in the handler: only an owner or
member of some library may aim server-side POSTs (403 otherwise). The URL is
encrypted at rest, never rendered back, and never logged here (G76).

The personal Audiobookshelf account: `POST /api/account/audiobookshelf` saves
or clears the caller's own key with the server address it is for, and `POST
/api/account/audiobookshelf-test` says whose account a key opens. The Test is
refused while the Audiobookshelf feature is off, and a saved key is refused
once the administrator has changed the address
(`user_settings.abs_key_for`). No route returns or logs the key (G76).
Importing that account's finished books is in `account_abs.py`.

The start page (`POST /api/account/start-page`): the page the installed app
opens on. The stored value is a name from `start_page`, refused unless it is
open to the caller now, and the live user is re-read before the write.

The theme (`POST /api/account/theme`): `light` or `dark`; blank clears the row,
and Shelf follows the device again. `auth.py` reads it with the session, so every
page a signed-in person opens has it as the class on `<html>`.

Sharing what you have finished (`POST /api/account/share-finished/{library_id}`): the
caller's own switch, one per library, off until they turn it on. It writes the
signed-in person's membership only, also while they read as a reader, so nobody
can turn it on for someone else. The person and their membership are re-read
under the write lock (G18, G210). The reply names the library, because sharing
in another one is not changed by it. What the switch shows is decided by
`finished_by_live` in `database.get_db`.

A session is required (`AuthMiddleware`), and so is a library: a session with
none gets the no-library page, as on every other path. The page renders no
library data.
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse

from app import i18n, live_user, start_page
from app.auth import may_set_notify_url, require_role
from app.database import get_db, get_setting
from app.features import require_feature
from app.json_body import json_object
from app.row_ids import RowId
from app.services import audiobookshelf
from app.services import hardcover as hc_svc
from app.services import membership
from app.services import notify
from app.services import user_settings

page_router = APIRouter()


def _hardcover_state(db, user_id: int) -> dict:
    """Whether the user saved a token, and whether one is in effect for them."""
    saved = user_settings.present(db, user_id, "hardcover_token")
    effective = bool(user_settings.effective_hardcover_token(db, user_id))
    return {"saved": saved, "effective": effective}


def _notify_state(db, user_id: int) -> dict:
    """Whether the user saved a notify URL, and the format it is sent in."""
    fmt = user_settings.get(db, user_id, "notify_format")
    return {
        "saved": user_settings.present(db, user_id, "notify_url"),
        "format": fmt if fmt in notify.FORMATS else notify.FORMATS[0],
    }


def _malformed_token(token: str) -> bool:
    """A token with a line break or other control character inside it (a
    paste across two lines): no header can carry it (diff review M4)."""
    return any(ord(c) < 32 or ord(c) == 127 for c in token)


def abs_key(user_id: int) -> tuple[str, str, str]:
    """`user_settings.abs_key_for` in one read transaction, closed on return,
    so nothing is held open while Audiobookshelf answers."""
    with get_db() as db:
        db.execute("BEGIN")
        return user_settings.abs_key_for(db, user_id)


def _abs_state(user_id: int) -> dict:
    """Whether the user saved an Audiobookshelf key, and whether it is usable."""
    state, _url, _key = abs_key(user_id)
    return {"saved": state in ("ready", "address_changed"), "usable": state == "ready"}


def _abs_key_is_sendable(key: str) -> bool:
    """Printable ASCII without spaces. Nothing else can go in a header, and the
    transport's error would quote the key."""
    return all(33 <= ord(c) <= 126 for c in key)


def abs_no_server() -> str:
    return i18n.gettext("Ask a server administrator to connect Audiobookshelf first")


def abs_address_changed() -> str:
    return i18n.gettext(
        "The Audiobookshelf server address has changed since you saved your key. Enter your key again."
    )


def abs_failure_message(kind: str) -> str:
    if kind == "refused":
        return i18n.gettext(
            "Audiobookshelf refused this key. Use an API key: the token that the "
            "Audiobookshelf web app uses stops working after an hour."
        )
    if kind == "unreachable":
        return i18n.gettext("Could not reach Audiobookshelf")
    return i18n.gettext("Audiobookshelf sent an unexpected reply")


def _notify_forbidden():
    return JSONResponse(
        {"ok": False, "message": i18n.gettext("Only an owner or member of a library can set a notification URL")},
        status_code=403,
    )


@page_router.get("/account")
async def account_page(request: Request, user=Depends(require_role("viewer"))):
    with get_db() as db:
        hc = _hardcover_state(db, user["id"])
        notify_state = _notify_state(db, user["id"])
        hc_may_stand_in = user["id"] == user_settings._stand_in_admin(db)
        share_finished = membership.share_finished_in(db, user["id"])
        stored_start = user_settings.get(db, user["id"], start_page.SETTING_KEY)
    abs_state, _url, _key = abs_key(user["id"])
    return request.app.state.templates.TemplateResponse(request, "account.html", {
        "hc_saved": hc["saved"],
        # The stand-in admin (D12): the server's token acts for them until they save one.
        "hc_stand_in": hc["effective"] and not hc["saved"],
        "hc_effective": hc["effective"],
        "hc_may_stand_in": hc_may_stand_in,
        # Import and export (diff review M1): the streams' own gate, editor
        # in the active library; the buttons follow the effective token.
        # Hidden while reading as, which the streams refuse (T8): they would
        # cross the reader's state with this person's Hardcover account.
        "hc_streams": (user.get("role") in ("admin", "editor")
                       and getattr(request.state, "reading_as", None) is None),
        "has_personal_hardcover": hc["effective"],
        "hc_on_account": True,
        "abs_state": abs_state,
        "share_finished": share_finished,
        "may_set_notify_url": may_set_notify_url(user),
        "notify_saved": notify_state["saved"],
        "notify_format": notify_state["format"],
        "start_choices": start_page.choices(user),
        "start_current": start_page.resolve(user, stored_start),
    })


@page_router.post("/api/account/hardcover")
async def save_hardcover_token(
    hardcover_token: str = Form(""),
    clear: str = Form(""),
    user=Depends(require_role("viewer")),
):
    """Save or clear the caller's own Hardcover token. A blank token keeps it."""
    token = hardcover_token.strip()
    if clear != "on" and _malformed_token(token):
        return {"ok": False, "message": i18n.gettext("Invalid token")}
    with get_db() as db:
        if clear == "on":
            user_settings.clear(db, user["id"], "hardcover_token")
            message = i18n.gettext("Hardcover token removed")
        elif token:
            # Re-checked at the route, not in `user_settings.put`: the
            # background loops call `put` too and have no request to answer.
            live_user.require_live_user(db, user["id"])
            user_settings.put(db, user["id"], "hardcover_token", token)
            message = i18n.gettext("Hardcover token saved")
        else:
            message = i18n.gettext("No change — your saved token is kept")
    # Read back on a fresh connection, after the write committed: reading a
    # credential can log (a ciphertext the key no longer opens), and a log
    # inside the write transaction stalls on the lock (G3).
    with get_db() as db:
        hc = _hardcover_state(db, user["id"])
    return {"ok": True, "message": message, **hc}


@page_router.post("/api/account/start-page")
async def save_start_page(start_page_name: str = Form("", alias="start_page"),
                          user=Depends(require_role("viewer"))):
    """Save the page the installed app opens on. Only a page open to the caller."""
    if not start_page.is_open(start_page_name, user):
        return {"ok": False, "message": i18n.gettext("That page is not available")}
    with get_db() as db:
        live_user.require_live_user(db, user["id"])
        user_settings.put(db, user["id"], start_page.SETTING_KEY, start_page_name)
    return {"ok": True, "message": i18n.gettext("Start page saved")}


@page_router.post("/api/account/theme")
async def save_theme(theme: str = Form(""), user=Depends(require_role("viewer"))):
    if theme not in ("", "light", "dark"):
        return {"ok": False, "message": i18n.gettext("Unknown theme")}
    with get_db() as db:
        live_user.require_live_user(db, user["id"])
        user_settings.put(db, user["id"], "theme", theme)
    return {"ok": True}


@page_router.post("/api/account/share-finished/{library_id}")
async def save_share_finished(library_id: RowId, on: str = Form(""),
                              user=Depends(require_role("viewer"))):
    """Turn the caller's own finished-items sharing on (`on=1`) or off, for
    one of their libraries."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, user["id"])
        try:
            membership.set_share_finished(db, library_id, user["id"], on == "1")
        except membership.NotAMember:
            return {"ok": False, "message": i18n.gettext("You are not in that library")}
        name = membership._household_name(db, library_id)
    message = (i18n.gettext("Owners and members of %(library)s can now see what you have finished.")
               if on == "1" else i18n.gettext("Your name no longer shows in %(library)s."))
    return {"ok": True, "message": message % {"library": name}}


@page_router.post("/api/account/hardcover-test")
async def test_hardcover_token(request: Request, user=Depends(require_role("viewer")),
                               _=Depends(require_feature("hardcover"))):
    """Test a typed token, or the caller's effective one when the field is blank."""
    data = await json_object(request) or {}
    token = str(data.get("token") or "").strip()
    if not token:
        with get_db() as db:
            token = user_settings.effective_hardcover_token(db, user["id"])
    if not token:
        return {"ok": False, "message": i18n.gettext("No token provided")}
    if _malformed_token(token):
        return {"ok": False, "message": i18n.gettext("Invalid token")}
    result = await hc_svc.test_connection(token)
    # Only the fields the page reads: never echo anything token-shaped.
    return {k: result[k] for k in ("ok", "username", "message") if k in result}


@page_router.post("/api/account/audiobookshelf")
async def save_abs_key(
    abs_token: str = Form(""),
    clear: str = Form(""),
    user=Depends(require_role("viewer")),
):
    """Save or clear the caller's own Audiobookshelf key. A blank key keeps it."""
    key = abs_token.strip()
    if clear != "on" and not _abs_key_is_sendable(key):
        return {"ok": False, "message": i18n.gettext("Invalid key")}
    with get_db() as db:
        if clear == "on":
            user_settings.clear(db, user["id"], "abs_token")
            user_settings.clear(db, user["id"], "abs_token_url")
            message = i18n.gettext("Audiobookshelf key removed")
        elif key:
            live_user.require_live_user(db, user["id"])  # as above
            # Read after the lock, so the key is filed under the address in force now.
            url = (get_setting(db, "abs_url") or "").strip()
            if not url:
                return {"ok": False, "message": abs_no_server()}
            user_settings.put(db, user["id"], "abs_token", key)
            user_settings.put(db, user["id"], "abs_token_url", url)
            message = i18n.gettext("Audiobookshelf key saved")
        else:
            message = i18n.gettext("No change — your saved key is kept")
    # After the write committed (G3), as above.
    return {"ok": True, "message": message, **_abs_state(user["id"])}


@page_router.post("/api/account/audiobookshelf-test")
async def test_abs_key(request: Request, user=Depends(require_role("viewer")),
                       _=Depends(require_feature("abs_sync"))):
    """Say whose account a typed key opens, or the caller's saved one when blank.

    Answers only `{ok, username}` or `{ok, message}`: the reply also carries
    the account's own token, which must not reach the page.
    """
    data = await json_object(request)
    typed = (data or {}).get("token")
    if data is None or not (typed is None or isinstance(typed, str)):
        return {"ok": False, "message": i18n.gettext("Invalid request")}
    key = (typed or "").strip()
    state, url, saved_key = abs_key(user["id"])
    if state == "no_server":
        return {"ok": False, "message": abs_no_server()}
    if not key:
        if state == "address_changed":
            return {"ok": False, "message": abs_address_changed()}
        key = saved_key
    if not key:
        return {"ok": False, "message": i18n.gettext("No key provided")}
    if not _abs_key_is_sendable(key):
        return {"ok": False, "message": i18n.gettext("Invalid key")}
    if url_err := audiobookshelf.validate_url(url):
        return {"ok": False, "message": url_err}
    result = await audiobookshelf.finished_listens(url, key)
    if isinstance(result, audiobookshelf.AbsFailure):
        return {"ok": False, "message": abs_failure_message(result.kind)}
    return {"ok": True, "username": result.username}


@page_router.post("/api/account/notify")
async def save_notify_url(
    notify_url: str = Form(""),
    notify_format: str = Form("ntfy"),
    clear: str = Form(""),
    user=Depends(require_role("viewer")),
):
    """Save or clear the caller's own notify URL and format. A blank URL keeps it."""
    if not may_set_notify_url(user):
        return _notify_forbidden()
    url = notify_url.strip()
    fmt = (notify_format or "").strip()
    if clear != "on":
        if fmt not in notify.FORMATS:
            return {"ok": False, "message": i18n.gettext("Unknown notification format")}
        if url and (url_err := notify.validate_url(url)):
            return {"ok": False, "message": url_err}
    with get_db() as db:
        if clear == "on":
            user_settings.clear(db, user["id"], "notify_url")
            user_settings.clear(db, user["id"], "notify_format")
            message = i18n.gettext("Notification URL removed")
        else:
            live_user.require_live_user(db, user["id"])  # as above
            if url:
                user_settings.put(db, user["id"], "notify_url", url)
            user_settings.put(db, user["id"], "notify_format", fmt)
            message = i18n.gettext("Notification settings saved")
    with get_db() as db:  # after the write committed (G3), as above
        state = _notify_state(db, user["id"])
    return {"ok": True, "message": message, **state}


@page_router.post("/api/account/notify-test")
async def test_notify_url(request: Request, user=Depends(require_role("viewer"))):
    """Send the test message to a typed URL, or to the caller's saved one when blank.

    Answers only `{ok, message}` with fixed messages: nothing from the
    target's response reaches the caller.
    """
    if not may_set_notify_url(user):
        return _notify_forbidden()
    data = await json_object(request)
    if data is None:
        return {"ok": False, "message": i18n.gettext("Invalid request")}
    raw_url, raw_fmt = data.get("url"), data.get("format")
    if (raw_url is not None and not isinstance(raw_url, str)) or (
        raw_fmt is not None and not isinstance(raw_fmt, str)
    ):
        return {"ok": False, "message": i18n.gettext("Invalid request")}
    url = (raw_url or "").strip()
    fmt = (raw_fmt or "").strip()
    if not url or not fmt:
        with get_db() as db:
            url = url or user_settings.get(db, user["id"], "notify_url")
            fmt = fmt or _notify_state(db, user["id"])["format"]
    if not url:
        return {"ok": False, "message": i18n.gettext("No URL provided")}
    if fmt not in notify.FORMATS:
        return {"ok": False, "message": i18n.gettext("Unknown notification format")}
    if url_err := notify.validate_url(url):
        return {"ok": False, "message": url_err}
    # As the real messages will come: the saved language, not this browser's.
    ok = await notify.send_test(url, fmt, i18n.person_locale(user["language"]))
    return {
        "ok": ok,
        "message": i18n.gettext("Test notification sent") if ok
        else i18n.gettext("Send failed — check the URL and server logs"),
    }
