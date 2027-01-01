import json
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app import config, i18n, next_page, numbers
from app.auth import require_server_admin
from app.crypto import SENSITIVE_KEYS, encrypt_value, get_encryption_key
from app.currency import CURRENCIES, invalidate_cache as invalidate_currency_cache
from app import features
from app.i18n import N_
from app.database import get_db, get_setting, set_setting
from app.file_response import SelfRemovingFileResponse
from app.nav import HIDEABLE_KEYS, invalidate_cache as invalidate_nav_cache, parse_hidden
from app.routers import checkouts
from app.services import audiobookshelf, audnexus, backup_tmp, db_restore, sendable, stored_credential, tiling, vision
from app.services.national import SEARCH_LANGS

router = APIRouter(prefix="/api/settings", dependencies=[Depends(require_server_admin())])

MAX_RESTORE_SIZE = 500 * 1024 * 1024  # 500 MB
#: The texts `crypto.decrypt_backup` raises, listed so the catalogs hold them.
BACKUP_REFUSALS = (
    N_("Not an encrypted Shelf backup"),
    N_("Wrong passphrase or corrupted backup file"),
)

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


#: Each key a form here can store, with the card and the label its field has on the
#: page. A label that names its service needs no card.
_KEY_FIELDS = {
    "abs_token": ("Audiobookshelf", N_("API Token")),
    "isbndb_api_key": ("", N_("ISBNdb API Key")),
    "tmdb_api_key": ("", N_("TMDb credential (API Key or Read Access Token)")),
    "hardcover_token": ("Hardcover", N_("Metadata token")),
    "google_books_api_key": ("Google Books", N_("API Key")),
    "librarything_token": ("LibraryThing", N_("API token")),
    "igdb_client_id": ("", N_("Twitch Client ID")),
    "igdb_client_secret": ("", N_("Twitch Client Secret")),
    "bgg_api_token": ("", N_("BGG API token")),
    "gameupc_api_key": ("", N_("GameUPC API key (optional)")),
    "discogs_token": ("Discogs", N_("Personal access token")),
    "anthropic_api_key": ("", N_("Anthropic API Key")),
    "openai_api_key": ("OpenAI", N_("API Key")),
}


#: One box removes both: Twitch needs the two together.
_IGDB_KEYS = frozenset({"igdb_client_id", "igdb_client_secret"})


def _ticked(form) -> set[str]:
    """The keys whose "Remove" box is ticked in this form."""
    keys = {key for key in _KEY_FIELDS if form.get(f"clear_{key}") == "on"}
    return keys | _IGDB_KEYS if keys & _IGDB_KEYS else keys


def _refused_keys(form) -> dict[str, tuple[str, str]]:
    """Each typed key that is refused, with its field's name and the reason. A blank
    field keeps the stored key, and a ticked box removes it, so neither is judged."""
    found = {}
    cleared = _ticked(form)
    for key, (card, label) in _KEY_FIELDS.items():
        typed = (form.get(key) or "").strip()
        if not typed or key in cleared:
            continue
        field = " ".join(filter(None, (card, i18n.gettext(label))))
        # Hardcover's own page shows its token with "Bearer " in front.
        if why := sendable.typed_problem(typed, bearer=key == "hardcover_token"):
            found[key] = (field, why)
    return found


def _key_refused(request: Request, refusal: str):
    """The answer to a save with a key that cannot be sent. htmx gets the message
    alone, with a 200 because it swaps no 4xx, and the card keeps its edits. After
    a plain form the next page says it. `refusal` never holds the key."""
    if request.headers.get("HX-Request") == "true":
        return request.app.state.templates.TemplateResponse(
            request, "fragments/settings/form_refusal.html", {"refusal": refusal})
    resp = RedirectResponse(url="/settings?tab=integrations", status_code=303)
    return next_page.say(request, resp, refusal, refused=True)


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


def _abs_refused(request: Request, refusal: str, plain_url: str):
    """The answer to a refused save of the Audiobookshelf card, as
    `_vision_refused` below. Only that card sends htmx here; the other forms on
    this route are plain and get the redirect."""
    if request.headers.get("HX-Request") != "true":
        return RedirectResponse(url=plain_url, status_code=303)
    return request.app.state.templates.TemplateResponse(
        request, "fragments/settings/abs_refusal.html", {"abs_refusal": refusal})


def _abs_saved_event() -> str:
    """Tells the card on screen whether an address and a token are available, as
    Sync Now needs both. The page load that follows a save may be stopped, and
    then the card stays (G287). Yes or no only, never the values. Read as the
    page reads them: a token that does not decrypt is not available. That read
    may log, so call this after the write block has closed (G3)."""
    with get_db() as db:
        url, token = (bool(get_setting(db, key)) for key in ("abs_url", "abs_token"))
    return json.dumps({"shelf-abs-saved": {"target": "body", "url": url, "token": token}})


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
        # Blank is decided before the slashes go: "///" is a bad address.
        public_url = (form.get("abs_public_url") or "").strip()
        if public_url and audiobookshelf.validate_url(public_url.rstrip("/")):
            return _abs_refused(request, "public_invalid", "/settings?abs_public_url_error=invalid")
    if "abs_url" in form:
        abs_url = (form.get("abs_url") or "").strip()
        # The card shows `ABS_URL` when it is set and posts it back: that
        # address is the server owner's, so it is not judged here.
        from_env = config.is_env_override("abs_url") and abs_url.rstrip("/") == (
            config.get_setting_value("abs_url").strip().rstrip("/"))
        if abs_url and not from_env and audiobookshelf.validate_url(abs_url.rstrip("/")):
            return _abs_refused(
                request, "invalid", "/settings?tab=integrations&abs_url_error=invalid#abs_url")
    if bad := _refused_keys(form):
        return _key_refused(request, sendable.refused(*next(iter(bad.values()))))
    cleared = _ticked(form)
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
                    # The answer reads the database, so the lock goes first.
                    db.rollback()
                    return _abs_refused(request, "token_needed", "/settings?abs_url_error=token_needed")
        for key in _INTEGRATION_KEYS:
            if (key not in form and not (key in _IGDB_KEYS and key in cleared)) or (
                    key == "abs_url" and keep_abs_url):
                continue
            value = (form.get(key) or "").strip()
            if key in ("abs_url", "abs_public_url"):
                value = value.rstrip("/")
            _upsert_setting(db, key, value, cleared=key in cleared)
    if "librarything_token" in form:
        from app.services.librarything import reset_cache
        reset_cache()
    invalidate_nav_cache()  # hardcover_token gates the Discover tab
    # A new page, so the token field is empty again.
    return _saved(request, _abs_saved_event() if "abs_url" in form or "abs_token" in form else None)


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


def _vision_refused(request: Request, refusal: str, plain_url: str):
    """The answer to a refused vision save. htmx gets the message alone, with a
    200 because it swaps no 4xx, and the card on screen keeps its edits. No form
    value goes in: one may be a key. The plain form gets its redirect."""
    if request.headers.get("HX-Request") != "true":
        return RedirectResponse(url=plain_url, status_code=303)
    return request.app.state.templates.TemplateResponse(
        request, "fragments/settings/vision_refusal.html",
        {"vision_refusal": refusal, "min_image_size": config.MIN_INGEST_LONG_EDGE,
         "max_image_size": config.MAX_INGEST_LONG_EDGE},
    )


@router.post("/vision")
async def update_vision_settings(
    request: Request,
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
    # Checked before anything is written. The address names the tab and the
    # provider field, so the page opens at the message above it. Only the chosen
    # provider's size can refuse the save: the form posts the other one from a
    # field that is hidden, and a bad one there leaves the stored size as it is.
    long_edges = {
        "ollama": tiling.submitted_long_edge(ollama_ingest_long_edge),
        "openai": tiling.submitted_long_edge(openai_ingest_long_edge),
    }
    if vision_provider in long_edges and long_edges[vision_provider] is None:
        return _vision_refused(
            request, vision_provider,
            f"/settings?tab=integrations&vision_size_error={vision_provider}#vision_provider",
        )
    # Only the chosen provider's key can refuse the save, as with the sizes: the
    # other field is hidden. A bad key in it is not saved, and the next page says so.
    bad_keys = _refused_keys(await request.form())
    if shown := bad_keys.get(f"{vision_provider}_api_key"):
        return _key_refused(request, sendable.refused(*shown))
    # Each API key clears independently via its own checkbox.
    clears = {"anthropic_api_key": clear_anthropic_api_key == "on",
              "openai_api_key": clear_openai_api_key == "on"}
    openai_url = openai_base_url.strip().rstrip("/")
    anthropic_key = "" if "anthropic_api_key" in bad_keys else anthropic_api_key.strip()
    openai_key = "" if "openai_api_key" in bad_keys else openai_api_key.strip()
    with get_db() as db:
        # Checked under the lock the writes use, so a rival save cannot store a
        # key in between (G18). Nothing in this block may log (G3).
        db.execute("BEGIN IMMEDIATE")
        if _openai_save_would_move(
            db, openai_url, typed=bool(openai_key), cleared=clears["openai_api_key"]
        ):
            # The answer reads the database, so the lock goes first.
            db.rollback()
            return _vision_refused(request, "key_needed", "/settings?openai_url_error=key_needed")
        for key, value in [
            ("vision_provider", vision_provider),
            ("anthropic_api_key", anthropic_key),
            ("anthropic_vision_model", anthropic_vision_model.strip()),
            ("openai_base_url", openai_url),
            ("openai_api_key", openai_key),
            ("openai_vision_model", openai_vision_model.strip()),
            ("openai_ingest_long_edge", long_edges["openai"]),
            ("ollama_url", ollama_url.strip().rstrip("/")),
            ("ollama_model", ollama_model.strip()),
            ("ollama_ingest_long_edge", long_edges["ollama"]),
        ]:
            if value is None:
                continue
            _upsert_setting(db, key, value, cleared=clears.get(key, False))
    invalidate_nav_cache()  # the vision provider and its key gate the Intake tab
    # A new page, so the key boxes are empty again.
    return _saved(request, left_out=" ".join(
        i18n.gettext("Saved, but without the %(field)s. %(reason)s") % {"field": field, "reason": why}
        for field, why in bad_keys.values()))


def _saved(request: Request, events: str | None = None, left_out: str = ""):
    """The answer of a save: Settings loads again and says so. `events` is an
    `HX-Trigger` for the card on screen, which stays if that load is stopped.
    `left_out` is said instead of "Saved", as an error: what was not stored."""
    if request.headers.get("HX-Request") == "true":
        resp = Response(headers={"HX-Redirect": "/settings"})
        if events:
            resp.headers["HX-Trigger"] = events
    else:
        resp = RedirectResponse(url="/settings", status_code=303)
    return next_page.say(request, resp, left_out or i18n.gettext("Saved"), refused=bool(left_out))


def _card_answer(request: Request, refusal: str | None = None):
    """The answer of a card whose refusal is one sentence: Lending, Trash, Buy
    links, Custom links, Price alerts and Release radar. Call it after the write block has
    closed. htmx gets a refusal as a fragment with a 200, because it swaps no
    4xx, and the card keeps its edits; a save loads Settings again. The plain
    form gets JSON or a redirect. `refusal` never holds a typed value: the
    notification address is a secret."""
    htmx = request.headers.get("HX-Request") == "true"
    if refusal is None:
        return _saved(request)
    if htmx:
        return request.app.state.templates.TemplateResponse(
            request, "fragments/settings/form_refusal.html", {"refusal": refusal})
    return {"ok": False, "message": refusal}


@router.post("/lending")
async def update_lending_settings(
    request: Request,
    lending_overdue_days: str = Form("28"),
    lending_remind_days: str = Form(""),
    notify_url: str = Form(""),
    notify_format: str = Form("ntfy"),
    clear_notify_url: str = Form(""),
):
    """Save lending/reminder settings.

    Separate from POST /api/settings on purpose: that handler writes its
    entire fixed key list from the form, so posting a partial form there
    would blank the integration credentials.
    """
    from app.services import loan_reminders
    from app.services.notify import FORMATS, validate_url

    days = numbers.whole(lending_overdue_days.strip() or "28", 0, checkouts.MAX_OVERDUE_DAYS)
    if days is None:
        return _card_answer(request, i18n.gettext("Overdue days must be a whole number from 0 to 36,500"))
    # A page that was open during the update has no such field, and changes nothing.
    ahead = None
    if "lending_remind_days" in await request.form():
        ahead = numbers.whole(lending_remind_days.strip() or str(loan_reminders.DEFAULT_DAYS),
                              0, loan_reminders.MAX_DAYS)
        if ahead is None:
            return _card_answer(request, i18n.gettext("Reminder days must be a whole number from 0 to 60"))
    fmt = (notify_format or "").strip()
    if fmt not in FORMATS:
        return _card_answer(request, i18n.gettext("Unknown notification format"))
    # A blank URL keeps the saved one; a typed one must be http(s) with a
    # host (D18). Refused before anything is written.
    url = notify_url.strip()
    if url and clear_notify_url != "on" and (url_err := validate_url(url)):
        return _card_answer(request, url_err)

    with get_db() as db:
        for key, value in [
            ("lending_overdue_days", str(days)),
            ("notify_url", url),
            ("notify_format", fmt),
        ]:
            _upsert_setting(db, key, value, cleared=clear_notify_url == "on" and key == "notify_url")
        if ahead is not None:
            _upsert_setting(db, loan_reminders.DAYS_KEY, str(ahead))
    return _card_answer(request)


@router.post("/trash")
async def update_trash_settings(request: Request, trash_retention_days: str = Form("180")):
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
        return _card_answer(request, i18n.gettext("Retention days must be a whole number"))

    with get_db() as db:
        _upsert_setting(db, "trash_retention_days", str(days))
        trash.settle_marker(db)
    trash.invalidate()
    return _card_answer(request)


@router.post("/price-alerts")
async def update_price_alert_settings(
    request: Request,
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
        return _card_answer(request, i18n.gettext("Drop threshold must be a whole number from 1 to %(max)s") % {"max": price_alerts.MAX_THRESHOLD_PCT})
    if not 1 <= cap <= price_alerts.MAX_NIGHTLY_CAP:
        return _card_answer(request, i18n.gettext("Books per night must be a whole number from 1 to %(max)s") % {"max": price_alerts.MAX_NIGHTLY_CAP})

    with get_db() as db:
        _upsert_setting(db, "price_alert_threshold_pct", str(threshold))
        _upsert_setting(db, "price_alert_nightly_cap", str(cap))
    return _card_answer(request)


@router.post("/buy-links")
async def update_buy_links_settings(
    request: Request,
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
        return _card_answer(request, i18n.gettext("Bookshop.org affiliate id is digits only, up to 12"))
    if amazon_tag and not buy_links.AMAZON_TAG_RE.fullmatch(amazon_tag):
        return _card_answer(request, i18n.gettext("Amazon tag may use letters, digits and hyphens, up to 40 characters"))
    if bookshop_host not in buy_links.BOOKSHOP_HOSTS:
        return _card_answer(request, i18n.gettext("Unknown Bookshop.org site"))
    if amazon_host not in buy_links.AMAZON_HOSTS:
        return _card_answer(request, i18n.gettext("Unknown Amazon marketplace"))

    with get_db() as db:
        _upsert_setting(db, "buy_links_bookshop_id", bookshop_id)
        _upsert_setting(db, "buy_links_bookshop_host", bookshop_host)
        _upsert_setting(db, "buy_links_amazon_tag", amazon_tag)
        _upsert_setting(db, "buy_links_amazon_host", amazon_host)
        _upsert_setting(db, "buy_links_open_library",
                        "1" if buy_links_open_library.strip() == "1" else "")
    return _card_answer(request)


@router.post("/custom-links")
async def update_custom_links_settings(request: Request):
    """Save the links shown on every item page.

    Separate from POST /api/settings for the same reason as /price-alerts. The
    card posts every row, so what is posted replaces what is saved. A row with
    no name and no address is no link. Nothing is written unless every row
    passes.
    """
    from app.services import custom_links

    form = await request.form()
    links = []
    for n in range(1, custom_links.MAX_LINKS + 1):
        name, url = (str(form.get(f"custom_link_{part}_{n}") or "").strip() for part in ("name", "url"))
        if not name and not url:
            continue
        if refusal := custom_links.problem(name, url):
            return _card_answer(request, i18n.gettext("Link %(number)s: %(problem)s") % {
                "number": n, "problem": refusal})
        links.append(custom_links.CustomLink(name, url))

    with get_db() as db:
        _upsert_setting(db, custom_links.SETTING, custom_links.dump(links))
    return _card_answer(request)


@router.post("/price-links")
async def update_price_links_settings(request: Request, price_links_ebay_host: str = Form("")):
    """Save the eBay site of Store Mode's price links. Blank turns them off."""
    from app.services import price_links

    host = price_links_ebay_host.strip()
    if host and host not in price_links.EBAY_HOSTS:
        return _card_answer(request, i18n.gettext("Unknown eBay site"))
    with get_db() as db:
        _upsert_setting(db, price_links.SETTING, host)
    return _card_answer(request)


@router.post("/release-radar")
async def update_release_radar_settings(request: Request, release_radar_cap: str = Form("50")):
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
        return _card_answer(request, i18n.gettext("Series per day must be a whole number from 1 to %(max)s") % {"max": release_radar.MAX_CAP})

    with get_db() as db:
        _upsert_setting(db, "release_radar_cap", str(cap))
    return _card_answer(request)


@router.post("/labels")
async def update_labels_settings(request: Request, copy_barcode_prefix: str = Form("")):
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
    return _saved(request)


@router.post("/public-address")
async def update_public_address(request: Request, public_address: str = Form("")):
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
    return _saved(request)


@router.post("/nav")
async def update_nav_settings(request: Request):
    """Save which nav tabs are visible.

    Each hideable tab gets a checkbox that posts "on" when checked (visible).
    Only keys in HIDEABLE_KEYS are ever considered — a forged 'browse' or
    'settings' checkbox, or any unknown key, is silently dropped, so those
    tabs can never end up in the stored hidden list.

    `shown` names every row the form had, as in the setup guide. A tab it does
    not name keeps what is stored: the page can be older than an upgrade that
    added a tab, and Trip list has no row while it is off. A form without any
    `shown` (sent by a script, or drawn before this rule) names them all.
    """
    form = await request.form()
    checked = {k for k in form.keys() if k in HIDEABLE_KEYS}
    shown = HIDEABLE_KEYS & set(form.getlist("shown")) if "shown" in form else HIDEABLE_KEYS
    with get_db() as db:
        # Read and written under one lock: two forms can name different tabs (G18).
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT value FROM settings WHERE key = 'nav_hidden_tabs'").fetchone()
        stored = parse_hidden(row["value"] if row else None) or set()
        hidden = (stored - shown) | (shown - checked)
        _upsert_setting(db, "nav_hidden_tabs", json.dumps(sorted(hidden)))
    invalidate_nav_cache()
    return _saved(request)


@router.post("/features/{key}")
async def set_feature(request: Request, key: str, enabled: str = Form(...)):
    """Turn a feature on ("1") or off ("0") from Settings → Features.

    Probes are not re-run here: the warning is the page's `data-confirm`
    step, and the stored flag is the only effect. Nothing is deleted.
    """
    if key not in features.FEATURES or enabled not in ("0", "1"):
        raise HTTPException(status_code=404 if key not in features.FEATURES else 400)
    with get_db() as db:
        features.set_feature_enabled(db, key, enabled == "1")
    return _saved(request)


@router.post("/profile")
async def set_profile(request: Request, profile: str = Form(...)):
    """Apply Minimal, Standard or Everything from Settings → Features.

    Validates and applies; the page's `data-confirm` decides whether to ask
    first, as for a single feature. Not under `/features/`, where the dynamic
    `/features/{key}` above would take it (G119).
    """
    if profile not in features.PROFILES:
        raise HTTPException(status_code=400)
    with get_db() as db:
        features.apply_profile(db, profile)
    return _saved(request)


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

    return _saved(request)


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

    # The server-wide URL is nobody's own, so it speaks the server's language.
    ok = await send_test(url, fmt, i18n.library_locale())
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
            message = str(e)
            return {"ok": False, "message": i18n.gettext(message)}

    try:
        saved = db_restore.restore(content)
    except db_restore.RestoreRefused as e:
        return {"ok": False, "message": str(e)}

    done = i18n.gettext("Database restored. All sessions invalidated. Restart the container to apply.")
    kept = i18n.gettext("Your previous library was saved as %(name)s in the data folder.") % {"name": saved}
    return {"ok": True, "message": f"{done} {kept}"}