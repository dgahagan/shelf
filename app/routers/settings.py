import json
import sqlite3
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import i18n
from app.auth import require_server_admin
from app.config import DATABASE_PATH, DATA_DIR
from app.crypto import SENSITIVE_KEYS, encrypt_value, get_encryption_key
from app.currency import CURRENCIES, invalidate_cache as invalidate_currency_cache
from app import features
from app.database import NewerDatabaseError, get_db, get_setting, refuse_newer_schema, set_setting
from app.file_response import SelfRemovingFileResponse
from app.nav import HIDEABLE_KEYS, invalidate_cache as invalidate_nav_cache
from app.services import audiobookshelf, audnexus, backup_tmp, stored_credential, vision
from app.services.national import SEARCH_LANGS

router = APIRouter(prefix="/api/settings", dependencies=[Depends(require_server_admin())])

MAX_RESTORE_SIZE = 500 * 1024 * 1024  # 500 MB

_INTEGRATION_KEYS = (
    "abs_url",
    "abs_public_url",
    "abs_token",
    "isbndb_api_key",
    "tmdb_api_key",
    "hardcover_token",
    "google_books_api_key",
    "librarything_token",
    "igdb_client_id",
    "igdb_client_secret",
    "bgg_api_token",
    "gameupc_api_key",
    "discogs_token",
)


def _upsert_setting(db, key: str, value: str, cleared: bool = False):
    """Write one setting. Sensitive keys are write-only: the page renders
    masked fields that post empty, so a blank submission keeps the stored
    value unless the matching clear checkbox was ticked."""
    if key in SENSITIVE_KEYS:
        if cleared:
            value = ""
        elif not value:
            return
        else:
            value = encrypt_value(value, get_encryption_key())
    set_setting(db, key, value)


def _raw_setting(db, key: str) -> str:
    """The stored row as it is: no environment override and no decryption."""
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return (row["value"] or "") if row else ""


def _abs_save_would_move(db, form) -> bool:
    """True when this form would point the kept Audiobookshelf token at another
    server. The remove box counts only with the token field beside it: the save
    loop skips an absent key, so without the field the token would be kept.
    The address compared is the stored row, not `ABS_URL`: the row is the
    address the token was saved with, and it applies again once the variable is
    removed."""
    return stored_credential.save_would_move(
        form.get("abs_url"), _raw_setting(db, "abs_url"),
        stored=bool(_raw_setting(db, "abs_token")),
        typed=bool((form.get("abs_token") or "").strip()),
        cleared="abs_token" in form and form.get("clear_abs_token") == "on",
    )


def _openai_save_would_move(db, new_url: str, typed: bool, cleared: bool) -> bool:
    """True when this save would point the kept OpenAI key at another server.
    A blank address means OpenAI itself, so both sides are compared as the
    address the key is really sent to. For the other integrations a blank means
    "off". The raw key row is read, so a key that no longer decrypts counts."""
    default = vision.DEFAULT_OPENAI_BASE_URL
    return stored_credential.save_would_move(
        new_url or default, _raw_setting(db, "openai_base_url") or default,
        stored=bool(_raw_setting(db, "openai_api_key")),
        typed=typed, cleared=cleared,
    )


@router.post("")
async def update_settings(request: Request):
    """Save integration settings.

    Only keys present in the submitted form are written — each integration
    section is its own form, and sections must not blank each other's values
    (previously handled by echoing every credential as a hidden input).
    """
    form = await request.form()
    # Validated before the transaction opens: a bad browser URL must leave the
    # whole submission untouched, not write the other fields and reject one.
    if "abs_public_url" in form:
        public_url = (form.get("abs_public_url") or "").strip().rstrip("/")
        if public_url and audiobookshelf.validate_url(public_url):
            return RedirectResponse(
                url="/settings?abs_public_url_error=invalid", status_code=303
            )
    keep_abs_url = False
    with get_db() as db:
        if "abs_url" in form:
            # Checked under the lock the writes use, so a rival save cannot
            # store a token in between (G18). Nothing here may log (G3).
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            if _abs_save_would_move(db, form):
                # The form shows `ABS_URL` when it is set, so saving the card
                # posts it. Keep the row, so the token stays with its address.
                keep_abs_url = stored_credential.may_use_stored(
                    form.get("abs_url"), get_setting(db, "abs_url"))
                if not keep_abs_url:
                    return RedirectResponse(
                        url="/settings?abs_url_error=token_needed", status_code=303
                    )
        for key in _INTEGRATION_KEYS:
            if key not in form or (key == "abs_url" and keep_abs_url):
                continue
            value = (form.get(key) or "").strip()
            if key in ("abs_url", "abs_public_url"):
                value = value.rstrip("/")
            _upsert_setting(db, key, value, cleared=form.get(f"clear_{key}") == "on")
    if "librarything_token" in form:
        from app.services.librarything import reset_cache
        reset_cache()
    invalidate_nav_cache()  # hardcover_token gates the Discover tab
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/google-books/test")
async def test_google_books(request: Request):
    """Test a submitted or configured Google Books API key."""
    from app.services import googlebooks

    try:
        body = await request.json()
    except Exception:
        return {"ok": False, "message": i18n.gettext("Invalid request")}
    if not isinstance(body, dict):
        return {"ok": False, "message": i18n.gettext("Invalid request")}

    raw_api_key = body.get("api_key")
    if raw_api_key is not None and not isinstance(raw_api_key, str):
        return {"ok": False, "message": i18n.gettext("Invalid request")}
    api_key = (raw_api_key or "").strip()
    if not api_key:
        with get_db() as db:
            api_key = get_setting(db, "google_books_api_key")
    if not api_key:
        return {"ok": False, "message": i18n.gettext("No API key configured")}
    return await googlebooks.test_connection(api_key)


@router.post("/vision")
async def update_vision_settings(
    vision_provider: str = Form(""),
    anthropic_api_key: str = Form(""),
    anthropic_vision_model: str = Form(""),
    openai_base_url: str = Form(""),
    openai_api_key: str = Form(""),
    openai_vision_model: str = Form(""),
    openai_ingest_long_edge: str = Form(""),
    ollama_url: str = Form(""),
    ollama_model: str = Form(""),
    ollama_ingest_long_edge: str = Form(""),
    clear_anthropic_api_key: str = Form(""),
    clear_openai_api_key: str = Form(""),
):
    """Save photo-intake vision settings.

    Separate handler (like /lending) so this partial form doesn't blank
    the other integration credentials.
    """
    if vision_provider not in ("", "anthropic", "openai", "ollama"):
        return {"ok": False, "message": i18n.gettext("Unknown vision provider")}
    ollama_long_edge = ollama_ingest_long_edge.strip()
    if ollama_long_edge and not ollama_long_edge.isdigit():
        return {"ok": False, "message": i18n.gettext("Ollama image size must be a whole number of pixels")}
    openai_long_edge = openai_ingest_long_edge.strip()
    if openai_long_edge and not openai_long_edge.isdigit():
        return {"ok": False, "message": i18n.gettext("OpenAI image size must be a whole number of pixels")}
    # Each API key clears independently via its own checkbox.
    clears = {"anthropic_api_key": clear_anthropic_api_key == "on",
              "openai_api_key": clear_openai_api_key == "on"}
    openai_url = openai_base_url.strip().rstrip("/")
    openai_key = openai_api_key.strip()
    with get_db() as db:
        # Checked under the lock the writes use, so a rival save cannot store a
        # key in between (G18). Nothing in this block may log (G3).
        db.execute("BEGIN IMMEDIATE")
        if _openai_save_would_move(
            db, openai_url, typed=bool(openai_key), cleared=clears["openai_api_key"]
        ):
            return RedirectResponse(
                url="/settings?openai_url_error=key_needed", status_code=303
            )
        for key, value in [
            ("vision_provider", vision_provider),
            ("anthropic_api_key", anthropic_api_key.strip()),
            ("anthropic_vision_model", anthropic_vision_model.strip()),
            ("openai_base_url", openai_url),
            ("openai_api_key", openai_key),
            ("openai_vision_model", openai_vision_model.strip()),
            ("openai_ingest_long_edge", openai_long_edge),
            ("ollama_url", ollama_url.strip().rstrip("/")),
            ("ollama_model", ollama_model.strip()),
            ("ollama_ingest_long_edge", ollama_long_edge),
        ]:
            _upsert_setting(db, key, value, cleared=clears.get(key, False))
    invalidate_nav_cache()  # the vision provider and its key gate the Intake tab
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/lending")
async def update_lending_settings(
    lending_overdue_days: str = Form("28"),
    notify_url: str = Form(""),
    notify_format: str = Form("ntfy"),
    clear_notify_url: str = Form(""),
):
    """Save lending/reminder settings.

    Separate from POST /api/settings on purpose: that handler writes its
    entire fixed key list from the form, so posting a partial form there
    would blank the integration credentials.
    """
    from app.services.notify import FORMATS, validate_url

    days = lending_overdue_days.strip() or "28"
    if not days.isdigit():
        return {"ok": False, "message": i18n.gettext("Overdue days must be a whole number")}
    fmt = (notify_format or "").strip()
    if fmt not in FORMATS:
        return {"ok": False, "message": i18n.gettext("Unknown notification format")}
    # A blank URL keeps the saved one; a typed one must be http(s) with a
    # host (D18). Refused before anything is written.
    url = notify_url.strip()
    if url and clear_notify_url != "on" and (url_err := validate_url(url)):
        return {"ok": False, "message": url_err}

    with get_db() as db:
        for key, value in [
            ("lending_overdue_days", days),
            ("notify_url", url),
            ("notify_format", fmt),
        ]:
            _upsert_setting(db, key, value, cleared=clear_notify_url == "on" and key == "notify_url")
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/trash")
async def update_trash_settings(trash_retention_days: str = Form("180")):
    """Save the Trash retention window.

    Separate from POST /api/settings on purpose, same as /lending: a partial
    form posted there would blank the integration credentials.
    """
    from app.services import trash

    raw = trash_retention_days.strip() or "180"
    # int() on an ASCII-only string: str.isdigit() also accepts "²" and other
    # Unicode digits, which get_retention_days then reads back as the default.
    try:
        days = int(raw) if raw.isascii() else -1
    except ValueError:
        days = -1
    if not 0 <= days <= trash.MAX_TRASH_RETENTION_DAYS:
        return {"ok": False, "message": i18n.gettext("Retention days must be a whole number")}

    with get_db() as db:
        _upsert_setting(db, "trash_retention_days", str(days))
        trash.settle_marker(db)
    trash.invalidate()
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/price-alerts")
async def update_price_alert_settings(
    price_alert_threshold_pct: str = Form("15"),
    price_alert_nightly_cap: str = Form("100"),
):
    """Save the price-alert drop threshold and nightly lookup cap.

    Separate from POST /api/settings for the same reason as /trash: a partial
    form posted there would blank the integration credentials.
    """
    from app.services import price_alerts

    def _whole(raw: str) -> int:
        # ASCII-only int(): str.isdigit() also accepts "²" (see /trash).
        raw = raw.strip()
        try:
            return int(raw) if raw.isascii() else -1
        except ValueError:
            return -1

    threshold = _whole(price_alert_threshold_pct)
    cap = _whole(price_alert_nightly_cap)
    if not 1 <= threshold <= price_alerts.MAX_THRESHOLD_PCT:
        return {"ok": False, "message": i18n.gettext("Drop threshold must be a whole number from 1 to %(max)s") % {"max": price_alerts.MAX_THRESHOLD_PCT}}
    if not 1 <= cap <= price_alerts.MAX_NIGHTLY_CAP:
        return {"ok": False, "message": i18n.gettext("Books per night must be a whole number from 1 to %(max)s") % {"max": price_alerts.MAX_NIGHTLY_CAP}}

    with get_db() as db:
        _upsert_setting(db, "price_alert_threshold_pct", str(threshold))
        _upsert_setting(db, "price_alert_nightly_cap", str(cap))
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/buy-links")
async def update_buy_links_settings(
    buy_links_bookshop_id: str = Form(""),
    buy_links_bookshop_host: str = Form(""),
    buy_links_amazon_tag: str = Form(""),
    buy_links_amazon_host: str = Form(""),
    buy_links_open_library: str = Form(""),
):
    """Save the owner's own affiliate tags and the Open Library choice for the buy links.

    Separate from POST /api/settings for the same reason as /price-alerts. A
    blank tag is valid and turns that store off. An unchecked checkbox posts
    nothing, so anything but "1" saves as off. Nothing is written unless every
    tag and host passes, so a refusal leaves every saved value, the checkbox
    included, as it was.
    """
    from app.services import buy_links

    bookshop_id = buy_links_bookshop_id.strip()
    amazon_tag = buy_links_amazon_tag.strip()
    bookshop_host = buy_links_bookshop_host.strip() or buy_links.DEFAULT_BOOKSHOP_HOST
    amazon_host = buy_links_amazon_host.strip() or buy_links.DEFAULT_AMAZON_HOST
    if bookshop_id and not buy_links.BOOKSHOP_ID_RE.fullmatch(bookshop_id):
        return {"ok": False, "message": i18n.gettext("Bookshop.org affiliate id is digits only, up to 12")}
    if amazon_tag and not buy_links.AMAZON_TAG_RE.fullmatch(amazon_tag):
        return {"ok": False, "message": i18n.gettext("Amazon tag may use letters, digits and hyphens, up to 40 characters")}
    if bookshop_host not in buy_links.BOOKSHOP_HOSTS:
        return {"ok": False, "message": i18n.gettext("Unknown Bookshop.org site")}
    if amazon_host not in buy_links.AMAZON_HOSTS:
        return {"ok": False, "message": i18n.gettext("Unknown Amazon marketplace")}

    with get_db() as db:
        _upsert_setting(db, "buy_links_bookshop_id", bookshop_id)
        _upsert_setting(db, "buy_links_bookshop_host", bookshop_host)
        _upsert_setting(db, "buy_links_amazon_tag", amazon_tag)
        _upsert_setting(db, "buy_links_amazon_host", amazon_host)
        _upsert_setting(db, "buy_links_open_library",
                        "1" if buy_links_open_library.strip() == "1" else "")
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/release-radar")
async def update_release_radar_settings(release_radar_cap: str = Form("50")):
    """Save the release-radar daily series cap.

    Separate from POST /api/settings for the same reason as /price-alerts: a
    partial form posted there would blank the integration credentials.
    """
    from app.services import release_radar

    # ASCII-only int(): str.isdigit() also accepts "²" (see /trash).
    raw = release_radar_cap.strip()
    try:
        cap = int(raw) if raw.isascii() else -1
    except ValueError:
        cap = -1
    if not 1 <= cap <= release_radar.MAX_CAP:
        return {"ok": False, "message": i18n.gettext("Series per day must be a whole number from 1 to %(max)s") % {"max": release_radar.MAX_CAP}}

    with get_db() as db:
        _upsert_setting(db, "release_radar_cap", str(cap))
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/labels")
async def update_labels_settings(copy_barcode_prefix: str = Form("")):
    """Save the copy-label prefix.

    Admin by the router dependency and deliberately not feature-gated, like
    the price-alert settings: an admin may set the prefix up before turning
    Collector tools on. Separate from POST /api/settings for the same reason
    as /trash — a partial form posted there would blank the credentials.
    """
    from app.services import copy_labels

    value = copy_labels.normalise_prefix(copy_barcode_prefix)
    if value is None:
        return RedirectResponse(url="/settings?labels_prefix_error=invalid", status_code=303)
    with get_db() as db:
        _upsert_setting(db, copy_labels.PREFIX_KEY, value)
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/public-address")
async def update_public_address(public_address: str = Form("")):
    """Save the address printed location codes open, or clear it when blank.

    Separate from POST /api/settings for the same reason as /labels. A refused
    address writes nothing; the redirect carries one of the fixed error codes
    from `public_address.normalise`, never what was typed.
    """
    from app.services import public_address as address_rules

    value, error = address_rules.normalise(public_address)
    if error:
        return RedirectResponse(url=f"/settings?public_address_error={error}", status_code=303)
    with get_db() as db:
        _upsert_setting(db, address_rules.KEY, value)
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/nav")
async def update_nav_settings(request: Request):
    """Save which nav tabs are visible.

    Each hideable tab gets a checkbox that posts "on" when checked (visible).
    Only keys in HIDEABLE_KEYS are ever considered — a forged 'browse' or
    'settings' checkbox, or any unknown key, is silently dropped, so those
    tabs can never end up in the stored hidden list.
    """
    form = await request.form()
    checked = {k for k in form.keys() if k in HIDEABLE_KEYS}
    hidden = sorted(HIDEABLE_KEYS - checked)
    with get_db() as db:
        _upsert_setting(db, "nav_hidden_tabs", json.dumps(hidden))
    invalidate_nav_cache()
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/features/{key}")
async def set_feature(key: str, enabled: str = Form(...)):
    """Turn a feature on ("1") or off ("0") from Settings → Features.

    Probes are not re-run here: the warning is the page's `data-confirm`
    step, and the stored flag is the only effect. Nothing is deleted.
    """
    if key not in features.FEATURES or enabled not in ("0", "1"):
        raise HTTPException(status_code=404 if key not in features.FEATURES else 400)
    with get_db() as db:
        features.set_feature_enabled(db, key, enabled == "1")
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/profile")
async def set_profile(profile: str = Form(...)):
    """Apply Minimal, Standard or Everything from Settings → Features.

    Validates and applies; the page's `data-confirm` decides whether to ask
    first, as for a single feature. Not under `/features/`, where the dynamic
    `/features/{key}` above would take it (G119).
    """
    if profile not in features.PROFILES:
        raise HTTPException(status_code=400)
    with get_db() as db:
        features.apply_profile(db, profile)
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/features/{key}/enable")
async def enable_feature(key: str):
    """Turn a feature on from its disabled page.

    Lands on the feature's own entry path from the registry. No request value
    (a `next` field, the Referer) is ever read for the target: echoing one
    would be an open redirect on an admin POST.
    """
    if key not in features.FEATURES:
        raise HTTPException(status_code=404)
    with get_db() as db:
        features.set_feature_enabled(db, key, True)
    return RedirectResponse(url=features.FEATURES[key].entry_path, status_code=303)


@router.post("/display")
async def update_display_settings(request: Request):
    """Save the display currency and metadata search language.

    Only writes when the posted code is known — an unknown code is silently
    dropped, same posture as /nav's key filtering. Currency is display
    only: Shelf never converts amounts between currencies. The search
    language steers which language's editions Open Library search prefers.
    """
    form = await request.form()
    code = (form.get("currency") or "").strip().upper()
    if code in CURRENCIES:
        with get_db() as db:
            _upsert_setting(db, "currency", code)
        invalidate_currency_cache()

    search_lang = (form.get("metadata_search_lang") or "").strip()
    if search_lang in SEARCH_LANGS:
        with get_db() as db:
            _upsert_setting(db, "metadata_search_lang", search_lang)

    # Audible marketplace for Audnexus lookups. Empty or unknown is refused
    # here, not in the markup (G104).
    audible_region = (form.get("audible_region") or "").strip()
    if audible_region in audnexus.REGIONS:
        with get_db() as db:
            _upsert_setting(db, "audible_region", audible_region)

    return RedirectResponse(url="/settings", status_code=303)


@router.post("/notify-test")
async def notify_test(request: Request):
    """Send a test notification to the URL provided in the request body."""
    from app.services.notify import send_test, validate_url

    try:
        body = await request.json()
    except Exception:
        return {"ok": False, "message": i18n.gettext("Invalid request")}
    if not isinstance(body, dict):
        return {"ok": False, "message": i18n.gettext("Invalid request")}

    raw_url = body.get("url")
    raw_fmt = body.get("format")
    if (
        (raw_url is not None and not isinstance(raw_url, str))
        or (raw_fmt is not None and not isinstance(raw_fmt, str))
    ):
        return {"ok": False, "message": i18n.gettext("Invalid request")}
    url = (raw_url or "").strip()
    fmt = raw_fmt or "ntfy"
    if not url:
        # Masked field posts empty — test the stored URL instead
        from app.database import get_setting
        with get_db() as db:
            url = get_setting(db, "notify_url")
    if not url:
        return {"ok": False, "message": i18n.gettext("No URL provided")}
    if url_err := validate_url(url):
        return {"ok": False, "message": url_err}

    ok = await send_test(url, fmt)
    return {"ok": ok, "message": i18n.gettext("Test notification sent") if ok else i18n.gettext("Send failed — check the URL and server logs")}


def _vacuum_backup() -> Path:
    """Copy the live database into this request's own temp file and return its
    path. The caller deletes it; a copy that fails removes its own file."""
    backup_tmp.sweep_stray()
    backup_path = backup_tmp.new_tmp()
    try:
        with get_db() as db:
            db.execute("VACUUM INTO ?", (str(backup_path),))
    except BaseException:
        backup_path.unlink(missing_ok=True)
        raise
    return backup_path


def _backup_response(path: Path, suffix: str) -> SelfRemovingFileResponse:
    """Send a backup temp file, deleted when the response ends (G199)."""
    return SelfRemovingFileResponse(
        str(path),
        filename=f"shelf_backup_{datetime.now():%Y%m%d_%H%M}{suffix}",
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/backup")
async def download_backup():
    """Download a plain backup of the SQLite database."""
    return _backup_response(_vacuum_backup(), ".db")


@router.post("/backup")
async def download_backup_encrypted(passphrase: str = Form("")):
    """Download a backup, AES-GCM-encrypted when a passphrase is provided —
    an off-site copy then exposes neither user hashes nor item data."""
    from app.crypto import encrypt_backup

    backup_path = _vacuum_backup()
    if not passphrase:
        return _backup_response(backup_path, ".db")

    # The plain copy goes as soon as it is read, before the slow encryption.
    try:
        plain = backup_path.read_bytes()
    finally:
        backup_path.unlink(missing_ok=True)

    encrypted = encrypt_backup(plain, passphrase)
    enc_path = backup_tmp.new_tmp()
    try:
        enc_path.write_bytes(encrypted)
    except BaseException:
        enc_path.unlink(missing_ok=True)
        raise
    return _backup_response(enc_path, ".db.enc")


@router.post("/restore")
async def restore_backup(request: Request):
    """Restore database from uploaded .db file. Requires container restart."""
    form = await request.form()
    db_file = form.get("file")
    if not db_file or not hasattr(db_file, "read"):
        return {"ok": False, "message": i18n.gettext("No file uploaded")}

    content = await db_file.read(MAX_RESTORE_SIZE + 1)
    if len(content) > MAX_RESTORE_SIZE:
        return {"ok": False, "message": i18n.gettext("File too large (max 500 MB)")}

    from app.crypto import is_encrypted_backup, decrypt_backup
    if is_encrypted_backup(content):
        passphrase = (form.get("passphrase") or "").strip()
        if not passphrase:
            return {"ok": False, "message": i18n.gettext("This backup is encrypted — enter its passphrase")}
        try:
            content = decrypt_backup(content, passphrase)
        except ValueError as e:
            return {"ok": False, "message": str(e)}

    tmp_path = DATA_DIR / "shelf_restore_tmp.db"
    tmp_path.write_bytes(content)

    # Validate: must be a valid Shelf SQLite database with the expected schema
    _REQUIRED_TABLES = {"items", "users", "settings"}
    _REQUIRED_COLUMNS = {
        "items": {"id", "title", "media_type"},
        "users": {"id", "username", "password", "role"},
        "settings": {"key", "value"},
    }

    conn = None
    try:
        conn = sqlite3.connect(str(tmp_path))

        # Reject databases with triggers (could execute arbitrary SQL on queries)
        triggers = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'"
        ).fetchall()
        if triggers:
            conn.close()
            tmp_path.unlink(missing_ok=True)
            return {"ok": False, "message": i18n.gettext("Database contains triggers — not allowed")}

        # Reject databases with views (could embed malicious SQL)
        views = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'view'"
        ).fetchall()
        if views:
            conn.close()
            tmp_path.unlink(missing_ok=True)
            return {"ok": False, "message": i18n.gettext("Database contains views — not allowed")}

        # Reject virtual tables (their module code runs on access)
        vtables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND sql LIKE 'CREATE VIRTUAL TABLE%'"
        ).fetchall()
        if vtables:
            conn.close()
            tmp_path.unlink(missing_ok=True)
            return {"ok": False, "message": i18n.gettext("Database contains virtual tables — not allowed")}

        # Reject databases with attached databases
        dbs = conn.execute("PRAGMA database_list").fetchall()
        if len(dbs) > 1:
            conn.close()
            tmp_path.unlink(missing_ok=True)
            return {"ok": False, "message": i18n.gettext("Database has attached databases — not allowed")}

        # Verify all required tables exist
        existing_tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        missing_tables = _REQUIRED_TABLES - existing_tables
        if missing_tables:
            conn.close()
            tmp_path.unlink(missing_ok=True)
            return {
                "ok": False,
                "message": i18n.gettext("Not a valid Shelf database (missing tables: %(tables)s)") % {"tables": ", ".join(sorted(missing_tables))},
            }

        # Verify required columns on each critical table
        for table, required_cols in _REQUIRED_COLUMNS.items():
            existing_cols = {
                row[1]
                for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
            }
            missing_cols = required_cols - existing_cols
            if missing_cols:
                conn.close()
                tmp_path.unlink(missing_ok=True)
                return {
                    "ok": False,
                    "message": i18n.gettext("Incompatible schema: '%(table)s' table is missing columns: %(columns)s") % {"table": table, "columns": ", ".join(sorted(missing_cols))},
                }

        # Refused here because the init_db() after the copy refuses it too, and
        # by then the live database would be gone.
        refuse_newer_schema(conn)

        conn.close()
    except NewerDatabaseError as e:
        conn.close()
        tmp_path.unlink(missing_ok=True)
        return {
            "ok": False,
            "message": i18n.gettext("This backup was made by a newer version of Shelf (database version %(found)s; this version supports up to %(supported)s). Update Shelf, then restore it.") % {"found": e.found, "supported": e.supported},
        }
    except Exception:
        # Close before the delete: SQLite leaves the -wal and -shm files of a
        # database that was deleted while open.
        if conn is not None:
            conn.close()
        tmp_path.unlink(missing_ok=True)
        return {"ok": False, "message": i18n.gettext("Invalid database file — must be a valid Shelf SQLite database")}

    # Replace the current database through SQLite, not the filesystem.
    #
    # A plain file copy overwrites shelf.db but leaves the live shelf.db-wal
    # and -shm sidecars in place, and any connection open at that moment
    # keeps them alive. SQLite then replays that stale WAL over the new file:
    # either the pre-restore data comes straight back — this endpoint
    # reporting success while nothing changed — or the mismatch surfaces as
    # "database disk image is malformed". backup() copies page by page
    # through SQLite, which holds the right locks and leaves the WAL
    # consistent with the file it belongs to.
    # Read before the copy: afterwards the live table no longer exists. Deleted
    # users' versions survive only in the high-water setting.
    from app.auth import TOKEN_VERSION_HIGH_WATER
    with get_db() as db:
        live_max = db.execute(
            "SELECT MAX(COALESCE((SELECT MAX(token_version) FROM users), 0), "
            "COALESCE((SELECT CAST(value AS INTEGER) FROM settings WHERE key = ?), 0))",
            (TOKEN_VERSION_HIGH_WATER,),
        ).fetchone()[0]

    src = sqlite3.connect(str(tmp_path))
    try:
        dest = sqlite3.connect(str(DATABASE_PATH))
        try:
            src.backup(dest)
        finally:
            dest.close()
    finally:
        src.close()
        tmp_path.unlink(missing_ok=True)

    # Invalidate every existing session. The restored rows carry their own, older
    # versions, so a flat bump could land on a version a live cookie still holds;
    # lifting every row above the pre-restore maximum refuses all of them. A
    # password change that commits between the live_max read and the copy can
    # still collide; the route is admin-only and that window is accepted.
    # Encrypted settings in the restored DB stay readable because the
    # encryption key lives outside the DB (env var or DATA_DIR/encryption.key)
    # and is unaffected by the restore. A backup from a *different* install
    # was encrypted with that install's key — startup migration logs a warning
    # and those credentials must be re-entered. Backups still encrypted under
    # the legacy JWT-derived key are re-encrypted on the required restart.
    from app.database import init_db
    init_db()  # bring an older restored DB up to the current schema first
    with get_db() as db:
        db.execute(
            "UPDATE users SET token_version = MAX(token_version, ?) + 1, updated_at = datetime('now')",
            (live_max,),
        )
    invalidate_nav_cache()  # the restored DB carries its own settings
    features.invalidate_cache()  # ...including its own feature.* rows

    return {"ok": True, "message": i18n.gettext("Database restored. All sessions invalidated. Restart the container to apply.")}