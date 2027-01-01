"""Music: a scanned barcode asks MusicBrainz (issue #251).

The lookup chain for a scanned music barcode, entered from
`items_common._scan_upc` at three points:

1. Duplicate check on the barcode alone — done by `_scan_upc` before it hands
   over, so a disc already on the shelf costs no lookup (and is promoted off
   the wishlist there, G100). An item changed from music to another type is
   not the disc, so an explicit music pick passes over it.
2. **Explicit music type** (`route_scan`): MusicBrainz is asked by barcode
   *before* UPC Item DB. A barcode is an exact identifier there, so the title
   ladder adds nothing. A miss or a failure is kept on `request.state` and
   `_scan_upc` carries on as before, so detection can still overrule a wrong
   hint, and nobody asks MusicBrainz a second time.
3. **Detected music** (`route_after_lookup`): the UPC Item DB record says
   "CD", so MusicBrainz is asked (once) before the film ladder.
4. **Auto with no UPC Item DB record**: MusicBrainz is asked once, and only a
   release whose format is a music format is accepted.

One release is looked up in full and filed with `music.insert_release_item`,
the sequence Explore → Music uses. Several releases render a choice card and
nothing is filed: the release id is a pressing identity, unique across every
household, so taking `[0]` could hold another household's slot (G74). A miss
or failure files the UPC Item DB title, and the card says why.

Not gated on the Music feature: scanning CDs is older than it, and a
household that never enabled Music would otherwise keep getting title-only
CDs with nothing to say why (design § 5). The `music_releases` row is data;
turning the feature on later shows it.

Like every item router, this module calls `items_common`, `music` and the
services through their module objects so tests can patch them (G37).
"""

import logging
import sqlite3

import httpx
from fastapi import APIRouter, Depends, Form, Request

from app.row_ids import StoredInt
from app import i18n
from app.auth import require_role
from app.config import HTTP_TIMEOUT, MEDIA_TYPES, MUSIC_MEDIA_TYPES
from app.database import get_db
from app.routers import items_common, music, scan_check
from app.services import fill_sessions, item_add, item_write, musicbrainz, provider_result, restore_report, scan_outcome, upcitemdb
from app.services import tags as tags_svc
from app.services import upc as upc_svc
from app.services.item_write import ItemValueError, insert_item

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

PROVIDER = "MusicBrainz"
SEARCH_LIMIT = 10


async def _search(upc_norm: str) -> provider_result.ProviderResult:
    """MusicBrainz's barcode search, with a real miss spelled `no_match`.

    `search_releases` answers HTTP 200 with `releases: []` as `found([])` —
    the normal miss on the live service. Every caller here routes on
    `.found`, so an empty list would reach `_resolve` with nothing to file
    and project no notice at all (triage codex-R3). Mapped here, before the
    result is kept on `request.state` or routed anywhere.
    """
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await musicbrainz.search_by_barcode(upc_norm, client, limit=SEARCH_LIMIT)
    if result.found and not result.payload:
        return provider_result.no_match("musicbrainz", status=result.status)
    return result


def release_media_type(release: dict) -> str | None:
    """`music._infer_media_type`, also reading a joined search summary.

    A search summary carries no `media` list, only `format_summary`, which
    joins every medium's format (`"CD, DVD"`). `_infer_media_type` tests the
    whole string and matches `cd` by equality, so a CD+DVD edition infers to
    nothing. Each part is tried in turn here; Explore's own use is unchanged
    (triage codex-R5).
    """
    found = music._infer_media_type(release)
    if found:
        return found
    for part in str(release.get("format_summary") or "").split(","):
        found = music._infer_media_type({"format_summary": part.strip()})
        if found:
            return found
    return None


async def route_scan(request: Request, templates, upc_norm: str, media_type: str | None,
                     location_id: int | None, mode: str = "add"):
    """Entry 1, an explicit music type: the card, or `None` to carry on.

    Asked before UPC Item DB. On anything but a hit the answer is kept as
    `request.state.scan_musicbrainz`, so `route_after_lookup` reuses it
    rather than asking again (one MusicBrainz request per scan).
    """
    if media_type not in MUSIC_MEDIA_TYPES:
        return None
    result = await _search(upc_norm)
    if result.found:
        return await _resolve(request, templates, upc_norm=upc_norm, releases=result.payload,
                              explicit_type=media_type, fallback_type=media_type,
                              title=None, location_id=location_id, mode=mode)
    request.state.scan_musicbrainz = result
    return None


async def route_after_lookup(request: Request, templates, upc_norm: str, hint: str | None,
                             detection, product_result, location_id: int | None, mode: str = "add"):
    """Entries 2 and 3, after UPC Item DB and detection: the card, or `None`.

    Detected music asks MusicBrainz unless entry 1 already did. A miss files
    the UPC Item DB title. With no title, a *failed* MusicBrainz (rate-limited,
    unreachable or a server error) renders the not-found card naming
    MusicBrainz (`_provider_miss_card`, #253); only a clean miss returns `None`
    so today's not-found card renders. Auto with no UPC Item DB record asks
    once and keeps only music releases, with the same rule when none survive.
    """
    queries = upcitemdb.search_queries((product_result.payload or {}).get("title") or "")
    explicit = hint if hint in MUSIC_MEDIA_TYPES else None
    if detection.media_type in MUSIC_MEDIA_TYPES:
        detect = {"detect_reason": detection.reason, "detect_overrode": detection.media_type != hint}
        mb = getattr(request.state, "scan_musicbrainz", None)
        if mb is None:
            mb = await _search(upc_norm)
        if mb.found:
            return await _resolve(request, templates, upc_norm=upc_norm, releases=mb.payload,
                                  explicit_type=explicit, fallback_type=detection.media_type,
                                  title=queries[0] if queries else None,
                                  location_id=location_id, mode=mode, **detect)
        if not queries:
            return _provider_miss_card(request, templates, upc_norm=upc_norm,
                                       media_type=detection.media_type, mb=mb, mode=mode)
        return await file_scan(request, templates, release=None, title=queries[0],
                               media_type=detection.media_type, upc_norm=upc_norm,
                               location_id=location_id, mode=mode,
                               enrich_status=scan_outcome.enrich_status(mb), **detect)
    if not queries and (hint or "auto") == "auto":
        mb = await _search(upc_norm)
        page = mb.payload if mb.found else []
        releases = [r for r in page if release_media_type(r)]
        if not releases:
            return _provider_miss_card(request, templates, upc_norm=upc_norm,
                                       media_type=detection.media_type, mb=mb, mode=mode)
        if len(page) >= SEARCH_LIMIT:
            # A full first page may hide more pressings on page 2, so a lone
            # music survivor is not known to be the only one (G74, codex-B1).
            return _choice_card(request, templates, upc_norm=upc_norm, releases=releases,
                                media_types={r.get("musicbrainz_release_id"): release_media_type(r)
                                             for r in releases},
                                location_id=location_id, mode=mode)
        # Detection's "filed as DVD" fallback reason does not apply: the
        # release's own format decided the type.
        return await _resolve(request, templates, upc_norm=upc_norm, releases=releases,
                              explicit_type=None, fallback_type="cd", title=None,
                              location_id=location_id, mode=mode)
    return None


def _provider_miss_card(request: Request, templates, *, upc_norm: str, media_type: str,
                        mb: provider_result.ProviderResult, mode: str,
                        product_offline: bool = False):
    """The not-found card naming MusicBrainz when it could not answer, or `None`.

    A barcode with no retail title has nothing to file, so a failed search
    used to fall through to the film path's not-found card, which reads the
    *product* lookup's state and drops MusicBrainz's (#253). Here a
    `quota`, `offline` or `unavailable` search renders that card itself, with
    the state, the bare provider name and `names_provider` — the copy
    stays in the template (G58). A clean miss returns `None`, so today's card
    renders. No `HX-Trigger`: the card is the toast's input (G62).

    MusicBrainz's failed state wins over the product lookup's, including an
    unreachable product lookup (#269, `offline_lookup_card`): the user picked
    a music type, both cards give connectivity advice, and only this one keeps
    the manual-add form. `product_offline` says the product lookup was
    unreachable too, so the scan logs `error` whatever MusicBrainz's state.
    """
    state = scan_outcome.not_found_status(mb)
    if state not in ("quota", "offline", "unavailable"):
        return None
    # An unreachable provider logs `error`, as every other path does
    # (`items_common._upc_lookup_error`); a rate limit is still a miss.
    items_common._log_scan(upc_norm, media_type,
                           "error" if product_offline or state in ("unavailable", "offline")
                           else "not_found", mode=mode)
    return templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "not_found", "isbn": upc_norm, "media_type": media_type,
         "message": i18n.gettext("Not found — add manually below"), "preview_cover": None,
         "enrich_status": state, "enrich_provider": PROVIDER, "names_provider": True,
         "locations": items_common._manual_form_locations()},
    )


def offline_lookup_card(request: Request, templates, *, upc_norm: str, media_type: str,
                        mode: str):
    """The MusicBrainz card for a scan whose UPC Item DB lookup was unreachable, or `None`.

    Called only from `items_common._scan_upc`'s `offline` return. `None` means
    the connectivity card stands: MusicBrainz was not asked (`scan_musicbrainz`
    is set only for an explicit music type, so Auto keeps the connectivity
    card) or it answered cleanly. Otherwise `_provider_miss_card` decides.
    """
    mb = getattr(request.state, "scan_musicbrainz", None)
    if mb is None:
        return None
    return _provider_miss_card(request, templates, upc_norm=upc_norm, media_type=media_type,
                               mb=mb, mode=mode, product_offline=True)


async def _resolve(request: Request, templates, *, upc_norm: str, releases: list[dict],
                   explicit_type: str | None, fallback_type: str, title: str | None,
                   location_id: int | None, mode: str, detect_reason: str = "",
                   detect_overrode: bool = False):
    """One release: look it up in full and file it. Several: the choice card.

    Never `[0]` of several (G74): a pressing is an identity, not a guess.
    """
    def type_of(release):
        return explicit_type or release_media_type(release) or fallback_type

    if len(releases) > 1:
        return _choice_card(request, templates, upc_norm=upc_norm, releases=releases,
                            media_types={r.get("musicbrainz_release_id"): type_of(r) for r in releases},
                            location_id=location_id, mode=mode)
    summary = releases[0]
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        full = await musicbrainz.lookup_release(summary.get("musicbrainz_release_id") or "", client)
    detect = {"detect_reason": detect_reason, "detect_overrode": detect_overrode}
    if full.found:
        return await file_scan(request, templates, release=full.payload, title=None,
                               media_type=explicit_type or release_media_type(full.payload) or type_of(summary),
                               upc_norm=upc_norm, location_id=location_id, mode=mode, **detect)
    return await file_scan(request, templates, release=None, title=title or summary.get("title"),
                           media_type=type_of(summary), upc_norm=upc_norm, location_id=location_id,
                           mode=mode, enrich_status=scan_outcome.enrich_status(full), **detect)


def _guard(db, upc_key: str | None, media_type: str, release_id: str | None):
    """`(holder's {id} or None, bind)` under the caller's write lock. Reads only.

    The barcode row first. Then, with a release, `music._release_holder`,
    which reads every household because the release id is still global
    (G176): ours, live or in Trash → `_answer` applies the add to it
    (decision 10); anyone else's → file unbound, naming nobody (decision 11).
    """
    existing = items_common._find_upc_row(db, upc_key, media_type) if upc_key else None
    holder = music._release_holder(db, release_id) if release_id else None
    if existing is None and holder is not None and holder["ours"]:
        existing = {"id": holder["item_id"]}
    return existing, holder is None


def _answer(db, item_id: int, *, owned: bool, location_id: int | None):
    """Apply the scan to the holder `_guard` found: `(id and title, bought)`.

    The row is read afterwards, because the live view hides it while in Trash.
    """
    bought = item_add.answer_holder(db, item_id, owned=owned, location_id=location_id).bought
    row = db.execute("SELECT id, title FROM items_live WHERE id = ?", (item_id,)).fetchone()
    return row, bought


async def file_scan(request: Request, templates, *, release: dict | None, title: str | None,
                    media_type: str, upc_norm: str, location_id: int | None, mode: str,
                    enrich_status: str | None = None, detect_reason: str = "",
                    detect_overrode: bool = False):
    """File one music scan and render its card — every music card's one path.

    With a release, `music.insert_release_item` (source `musicbrainz`, the
    `music_releases` row in the same transaction, G118). Without one, the
    title alone (source `upc`), with `enrich_status` saying why.

    A scan that asks first (#340) gets the check card, and nothing is written.
    A release with too many tracks for its ticket answers with the choice card
    of that one release, whose pick looks it up again by its exact id.
    """
    upc_key = upc_svc.normalize_upc(upc_norm) if upc_norm else None
    release_id = (release or {}).get("musicbrainz_release_id")
    owned = mode != "wishlist"
    if scan_check.active(request):
        record = release or {}
        year = record.get("release_date") or record.get("first_release_date") or ""
        return scan_check.answer(
            request, templates, filer="music",
            args={"release": release, "title": title, "media_type": media_type, "upc_norm": upc_norm,
                  "enrich_status": enrich_status, "detect_reason": detect_reason,
                  "detect_overrode": detect_overrode},
            shown={"title": record.get("title") or title, "authors": record.get("artist_credit"),
                   "publisher": record.get("label"), "publish_year": year[:4],
                   "media_type": media_type, "code": upc_norm,
                   "cover_url": scan_check.cover_address(musicbrainz.front_cover_url(release))},
            find=lambda db: _guard(db, upc_key, media_type, release_id)[0],
            slot={"upc": upc_key, "media_type": media_type}, key={"upc": upc_key}, provider=PROVIDER,
            too_large=None if release is None else lambda: _choice_card(
                request, templates, upc_norm=upc_norm, releases=[release],
                media_types={release_id: media_type}, location_id=location_id, mode=mode))
    existing = None
    item_id = None
    value_error = None
    promoted = False
    try:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")  # G18: the guards and the insert see one state
            existing, bind = _guard(db, upc_key, media_type, release_id)
            if existing is None and release is not None:
                item_id = music.insert_release_item(
                    db, release, media_type=media_type, upc=upc_key,
                    location_id=location_id, owned=owned, bind=bind)
            elif existing is None:
                item_id = insert_item(db, title=title, media_type=media_type, location_id=location_id,
                                      upc=upc_key, source="upc", owned=1 if owned else 0,
                                      wishlisted=not owned)
            if existing is not None:
                existing, promoted = _answer(db, existing["id"], owned=owned, location_id=location_id)
    except ItemValueError as e:  # a stale location (#54)
        value_error = str(e)
    except sqlite3.IntegrityError:
        # Caught outside the block: `get_db` commits on a normal exit, so a
        # catch inside it would commit a half-written release (triage
        # codex-R4). The block above rolled back; re-find in a fresh one. A
        # Shelf Fill claim spent in it was rolled back too, so arm it again.
        fill_sessions.rearm_claim()
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing, _bind = _guard(db, upc_key, media_type, release_id)
            if existing is None:
                raise
            existing, promoted = _answer(db, existing["id"], owned=owned, location_id=location_id)

    # `_log_scan` opens its own connection: after the write block (G3).
    if value_error:
        items_common._log_scan(upc_norm, media_type, "error", None, mode)
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": upc_norm, "message": value_error},
        )
    if existing:
        return items_common._duplicate_card(request, templates, upc_norm, media_type, existing,
                                            promoted, mode, upc=upc_key)

    status = restore_report.restored_status(item_id, "wishlisted" if mode == "wishlist" else "added")
    cover_path = None
    if release_id:
        # Refuses to overwrite a cover, so a restored row keeps the user's.
        await music._apply_bound_release_artwork(item_id, release_id)
        with get_db() as db:
            row = db.execute("SELECT cover_path FROM items_live WHERE id = ?", (item_id,)).fetchone()
        cover_path = row["cover_path"] if row else None
    items_common._log_scan(upc_norm, media_type, status, item_id, mode)
    shown_title = release["title"] if release else title
    return templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {
            "status": status, "isbn": upc_norm,
            **({"title": shown_title, "authors": (release or {}).get("artist_credit"),
                "cover_path": cover_path}
               if status != "restored" else restore_report.restored_card(item_id, mode)),
            "item_id": item_id,
            "source": PROVIDER if release else "upc",
            "media_type_label": i18n.gettext(MEDIA_TYPES.get(media_type, media_type)),
            "media_type": media_type,
            "detect_reason": detect_reason, "detect_overrode": detect_overrode,
            "enrich_status": enrich_status, "enrich_provider": PROVIDER if enrich_status else None,
            "also_in": items_common._also_in(request, upc=upc_key),
        },
    )


def _choice_card(request: Request, templates, *, upc_norm: str, releases: list[dict],
                 media_types: dict, location_id: int | None, mode: str,
                 pick_action: str = "/api/music/scan-add", fill_session_id: int | None = None,
                 fill_entry: int | str = "", fill_snapshot: dict | None = None):
    """The pressings a barcode names: one Add button each, carrying the barcode.

    Not logged: nothing was filed yet, and the pick logs itself. `media_types`
    maps each release id to the type its row files as. `pick_action` is
    where the rows post, so Shelf Fill can send the pick back through its own
    route (triage codex-R1). The `fill_*` keywords are Shelf Fill's session
    (T9): Decide later, and the put-aside entry a pick resolves.
    """
    return templates.TemplateResponse(
        request, "fragments/music_scan_choices.html",
        {"status": "music_choice", "upc": upc_norm, "releases": releases,
         "media_types": media_types, "location_id": location_id or "", "mode": mode,
         "pick_action": pick_action, "fill_session_id": fill_session_id,
         "fill_entry": fill_entry, "fill_snapshot": fill_snapshot},
    )


async def pick_release(request: Request, templates, *, release_id: str, upc: str, media_type: str,
                       location_id: int | None, mode: str, tags: str, reading_status: str):
    """File the release a choice card's Add button named; return the card.

    Shared by `POST /api/music/scan-add` and Shelf Fill's own pick route, so
    each host's post-processing wraps the same filing (G103).
    """
    mode = "wishlist" if mode == "wishlist" else "add"
    upc_raw = upc.strip() or None
    if upc_raw and upc_svc.detect_barcode_type(upc_raw) != "upc":
        upc_raw = None
    release_id = release_id.strip()

    def error(message):
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": upc_raw or "", "message": message})

    if not release_id:
        return error(i18n.gettext("Could not fetch this release from MusicBrainz"))
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        full = await musicbrainz.lookup_release(release_id, client)
    if not full.found:
        return error(i18n.gettext("Could not fetch this release from MusicBrainz"))
    release = full.payload
    chosen = media_type.strip()
    if chosen not in MUSIC_MEDIA_TYPES:
        chosen = release_media_type(release) or "cd"
    try:
        with tags_svc.default_tags(tags), item_write.default_reading_status(reading_status):
            return await file_scan(request, templates, release=release, title=None,
                                   media_type=chosen, upc_norm=upc_raw or "",
                                   location_id=location_id, mode=mode)
    except item_write.InvalidReadingStatus as e:
        return error(str(e))


@router.post("/music/scan-add")
async def add_scanned_release(
    request: Request,
    release_id: str = Form(...),
    upc: str = Form(""),
    media_type: str = Form(""),
    location_id: StoredInt | None = Form(None),
    mode: str = Form("add"),
    tags: str = Form(""),
    reading_status: str = Form(""),
    _=Depends(require_role("editor")),
):
    """Add the pressing chosen on a scan's choice card (not Music-gated, design 5)."""
    return await pick_release(request, request.app.state.templates, release_id=release_id, upc=upc,
                              media_type=media_type, location_id=location_id, mode=mode,
                              tags=tags, reading_status=reading_status)
