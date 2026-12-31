"""First-class music catalogue routes built around exact MusicBrainz releases."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from typing import Annotated, NamedTuple

import httpx
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.row_ids import FormInt, QueryInt, RowId, SQLITE_INT_MIN, StoredInt
from app import auth, config, features, i18n, next_page
from app.auth import require_role
from app.features import require_feature
from app.config import HTTP_TIMEOUT, MAX_PAGE, MEDIA_TYPES, MUSIC_MEDIA_TYPES
from app.database import get_db, get_setting
from app.routers import items_common
from app.services import cover_fill, covers, discogs, discogs_selection, music_catalog, music_match, musicbrainz
from app.services import upc as upc_svc
from app.services import item_add, item_write
from app.services.item_write import insert_item, update_item_fields
from app.services.write_targets import ItemValueError, UnknownLocationError, validated_location_id

logger = logging.getLogger(__name__)

router = APIRouter()
_CATALOGUE_PAGE_SIZE = 250


def _year(value: str | None) -> int | None:
    text = (value or "").strip()
    return int(text[:4]) if len(text) >= 4 and text[:4].isdigit() else None


def _infer_media_type(release: dict) -> str | None:
    """Map recognised MusicBrainz medium formats onto Shelf's music family.

    Unknown formats deliberately stay unset so the add screen asks the user
    instead of exposing a permanent catch-all media type or guessing CD.
    Exact provider format strings are still retained in ``music_media`` and
    ``music_releases.format_summary``.
    """
    formats = [
        str(m.get("format") or "").casefold()
        for m in release.get("media") or []
        if isinstance(m, dict)
    ]
    summary = str(release.get("format_summary") or "").casefold()
    if not formats and summary:
        formats = [summary]

    for fmt in formats:
        if "vinyl" in fmt or fmt in {'7"', '10"', '12"'}:
            return "vinyl"
        if "cassette" in fmt:
            return "cassette"
        if fmt == "cd" or "compact disc" in fmt:
            return "cd"
        if "digital" in fmt:
            return "digital_music"
    return None


def _provider_error(result) -> str | None:
    if result is None or result.found:
        return None
    return {
        "rate_limited": i18n.gettext("MusicBrainz is rate-limiting requests. Try again shortly."),
        "transport_failed": i18n.gettext("MusicBrainz could not be reached."),
        "rejected": i18n.gettext("MusicBrainz rejected the request."),
        "no_match": i18n.gettext("No matching releases were found."),
    }.get(result.outcome, i18n.gettext("MusicBrainz search failed."))


def _discogs_error(result) -> str | None:
    if result is None or result.found:
        return None
    return {
        "rate_limited": i18n.gettext("Discogs is rate-limiting requests. Try again shortly."),
        "transport_failed": i18n.gettext("Discogs could not be reached."),
        "rejected": i18n.gettext("Discogs rejected the request. Check the configured token."),
        "no_match": i18n.gettext("No matching Discogs releases were found."),
    }.get(result.outcome, i18n.gettext("Discogs lookup failed."))


def _music_types_sql() -> tuple[str, tuple[str, ...]]:
    values = tuple(sorted(MUSIC_MEDIA_TYPES))
    return ",".join("?" for _ in values), values


async def _apply_release_artwork(item_id: int, release_id: str) -> None:
    """Fill a missing cover from Cover Art Archive without overwriting one.

    The release is already filed, so a covers folder that cannot be read or
    written costs the artwork and nothing else.
    """
    try:
        seen = cover_fill.read(item_id)
        if not seen or seen["cover_path"]:
            return

        staged = covers.Staged()
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            art = await musicbrainz.cover_art(release_id, client)
            candidates = art.payload if art.found else []
            front = next((c for c in candidates if c.get("front")), None)
            chosen = front or (candidates[0] if candidates else None)
            if not chosen:
                return
            await covers._download_to_item(
                item_id, chosen.get("cover_url") or chosen["url"], client, into=staged)
        cover_fill.attach(seen, staged.content, same=("media_type",), touch=True)
    except OSError:
        logger.warning("Could not store the artwork of item %s", item_id, exc_info=True)


async def _apply_bound_release_artwork(item_id: int, release_id: str) -> None:
    """Artwork for the release the row is bound to, not the one just asked for.

    A restore keeps the stored `music_releases` row, which may name another
    pressing than the incoming one (diff review codex-B2). With no bound row
    (filed unbound, or title-only) the incoming release is the best there is.
    """
    with get_db() as db:
        row = db.execute(
            "SELECT musicbrainz_release_id FROM music_releases WHERE item_id = ?", (item_id,)
        ).fetchone()
    await _apply_release_artwork(item_id, (row["musicbrainz_release_id"] if row else None) or release_id)


@router.get("/music")
async def music_page(
    request: Request,
    q: str = Query(""),
    artist: str = Query(""),
    barcode: str = Query(""),
    catalog_number: str = Query(""),
    page: Annotated[int, Query(ge=SQLITE_INT_MIN, le=MAX_PAGE)] = 1,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("music")),
):
    """Browse catalogued music and search exact MusicBrainz releases."""
    if request.headers.get("HX-Target") == "music-catalogue":
        # A library or reader switch in another tab needs a whole new page.
        if not auth.page_owner_matches(request, request.state.user, request.state.reading_as):
            # Keep the mount and omit the fragment so the browser reloads.
            return HTMLResponse(headers={"HX-Redirect": f"{config.BASE_PATH}/music?page={max(1, page)}"})
        return items_common.with_focus(_music_page(request, page=page), "music-catalogue-title")

    q = q.strip()[:200]
    artist = artist.strip()[:200]
    typed_barcode = barcode.strip()[:64]
    barcode = upc_svc.normalize_barcode(typed_barcode)[:32]
    catalog_number = catalog_number.strip()[:100]
    results: list[dict] = []
    error = None
    if typed_barcode and not barcode:
        # Also with a title beside it: a search without the barcode would look
        # like an answer to it.
        barcode = typed_barcode
        error = i18n.gettext("A barcode is made of digits. Correct it or clear the field, then search again.")
    elif q or artist or barcode or catalog_number:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            result = await musicbrainz.search_releases(
                q,
                client,
                artist=artist or None,
                barcode=barcode or None,
                catalog_number=catalog_number or None,
                limit=20,
            )
        if result.found:
            results = result.payload or []
            for release in results:
                media_type = _infer_media_type(release)
                release["shelf_media_type"] = media_type
                if media_type:
                    label = MEDIA_TYPES[media_type]
                    release["shelf_media_label"] = i18n.gettext(label)
                else:
                    release["shelf_media_label"] = i18n.gettext("Choose format")
        else:
            error = _provider_error(result)
    return _music_page(request, page=page, q=q, artist=artist, barcode=barcode,
                       catalog_number=catalog_number, results=results, error=error)


def _music_page(request, *, page=1, q="", artist="", barcode="", catalog_number="",
                results=(), error=None, refused_add=False, status_code=200):
    """The Music page as it is now. Opens its own connection, so call it only
    after a write block has closed (G112)."""
    placeholders, music_types = _music_types_sql()
    where = f"i.media_type IN ({placeholders})"
    with get_db() as db:
        db.execute("BEGIN")  # Count and fetch from the same snapshot (G228).
        total = db.execute(f"SELECT COUNT(*) FROM items_live i WHERE {where}", music_types).fetchone()[0]
        pages = max(1, (total + _CATALOGUE_PAGE_SIZE - 1) // _CATALOGUE_PAGE_SIZE)
        page = min(max(1, page), pages)  # A bookmarked last page may have disappeared.
        offset = (page - 1) * _CATALOGUE_PAGE_SIZE
        items = db.execute(
            f"""SELECT i.id, i.title, i.authors, i.media_type, i.cover_path,
                       i.publish_year, mr.format_summary, mr.catalog_number,
                       mr.release_date
                FROM items_live i
                LEFT JOIN music_releases mr ON mr.item_id = i.id
                WHERE {where}
                ORDER BY i.authors COLLATE NOCASE, i.title COLLATE NOCASE, i.id
                LIMIT ? OFFSET ?""",
            (*music_types, _CATALOGUE_PAGE_SIZE, offset),
        ).fetchall()
        locations = db.execute(
            "SELECT id, name FROM locations_live ORDER BY sort_order, name"
        ).fetchall()

    return request.app.state.templates.TemplateResponse(
        request,
        "music.html",
        {
            "items": items,
            "page": page,
            "pages": pages,
            "offset": offset,
            "total": total,
            "page_owner": auth.page_owner(request.state.user, request.state.reading_as),
            "results": results,
            "error": error,
            "refused_add": refused_add,
            "q": q,
            "artist": artist,
            "barcode": barcode,
            "catalog_number": catalog_number,
            "locations": locations,
            "music_media_types": {
                key: MEDIA_TYPES[key]
                for key in MEDIA_TYPES
                if key in MUSIC_MEDIA_TYPES
            },
        },
        status_code=status_code,
    )


def _add_refused(request, status_code, sentence):
    """The Music page with why nothing was added, and no search results: a new
    search could be refused as well. The browser's Back returns to the search
    and runs it again."""
    return _music_page(request, error=sentence, refused_add=True, status_code=status_code)


def _release_holder(db, release_id: str):
    """The item holding this MusicBrainz release, with `ours` saying whether
    it is this household's. `musicbrainz_release_id` is unique across every
    household (Households 1b left it global), so the read sees all of them, and the caller names
    nothing about a holder that is not ours (Households 1a, diff review B3).

    Only a music item of ours holds a release. An item changed to another type
    keeps the id until the release is saved elsewhere, and
    `music_catalog.save_release` then takes it from that item."""
    holder = db.execute(
        "SELECT r.item_id AS item_id, i.media_type, i.household_id = (SELECT household_id FROM temp._scope) AS ours "
        "FROM music_releases r JOIN items i ON i.id = r.item_id "
        "WHERE r.musicbrainz_release_id = ?",
        (release_id,),
    ).fetchone()
    if holder is not None and holder["ours"] and holder["media_type"] not in MUSIC_MEDIA_TYPES:
        return None
    return holder


def insert_release_item(
    db,
    release: dict,
    *,
    media_type: str,
    upc: str | None,
    location_id: int | None,
    owned: bool,
    bind: bool = True,
) -> int:
    """File one MusicBrainz release as an item, and bind the release to it.

    The add sequence Explore → Music and the UPC scan share. It runs inside
    the caller's `with get_db()` block and opens no connection or
    transaction of its own, so the item row and its `music_releases` row
    commit together (G118).

    `bind=False` is the "held by another household" path: it writes the
    item and no release row, since `musicbrainz_release_id` is still unique
    across households. The caller decides `bind` from `_release_holder`
    under its own write lock (G176), and names nothing about that holder.
    """
    publish_year = _year(release.get("release_date")) or _year(
        release.get("first_release_date")
    )
    item_id = insert_item(
        db,
        title=release["title"],
        authors=release.get("artist_credit"),
        upc=upc,
        media_type=media_type,
        publisher=release.get("label"),
        publish_year=publish_year,
        location_id=location_id,
        owned=1 if owned else 0,
        wishlisted=not owned,
        source="musicbrainz",
    )
    # A restore through the barcode keeps its stored release record, as a
    # live twin would (it writes nothing). One that has none, then trashed —
    # filed title-only by a scan or by hand, or filed unbound because another
    # household held the release — still gets this release. (A scan that
    # matches a release does write `music_releases`, through this helper.)
    if bind and not (item_write.was_restored(item_id) and db.execute(
        "SELECT 1 FROM music_releases WHERE item_id = ?", (item_id,)
    ).fetchone()):
        music_catalog.save_release(db, item_id, release)
    return item_id


def _release_taken() -> str:
    """The refusal for a release another item holds. The holder may be in Trash
    or in another household, so it says no more than that (G176)."""
    return i18n.gettext("This release is already in a library or in Trash.")


def _held_item_page(item_id: int, answer: item_add.Answer) -> RedirectResponse:
    flag = "?restored=1" if answer.outcome == "restored" else ""
    return RedirectResponse(f"/music/item/{item_id}{flag}", status_code=303)


@router.post("/api/music/add")
async def add_music_release(
    request: Request,
    release_id: str = Form(""),
    media_type: str = Form(""),
    location_id: StoredInt | None = Form(None),
    owned: FormInt = 1,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("music")),
):
    """Add one exact MusicBrainz release to Shelf."""
    release_id = release_id.strip()
    if not release_id:
        return RedirectResponse("/music", status_code=303)

    # The earliest guard that can return the row, and the usual one: a held
    # release is answered here, without a lookup (G100). `_release_holder`
    # sees Trash and every household, so check `ours` before touching the item.
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: the read and the purchase see one state
        existing = _release_holder(db, release_id)
        if existing is not None and existing["ours"]:
            answer = item_add.answer_holder(
                db, existing["item_id"], owned=bool(owned), location_id=location_id)
    if existing is not None:
        if not existing["ours"]:
            return _add_refused(
                request, 400, i18n.gettext("This release is already in another library on this server."))
        return _held_item_page(existing["item_id"], answer)

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await musicbrainz.lookup_release(release_id, client)
    if not result.found:
        return _add_refused(request, 502, _provider_error(result))

    release = result.payload
    if media_type not in MUSIC_MEDIA_TYPES:
        media_type = _infer_media_type(release) or ""
    if not media_type:
        return _add_refused(request, 400, i18n.gettext("Choose a music format before adding this release"))

    provider_barcode = upc_svc.normalize_upc(release.get("barcode") or "") or None
    # MusicBrainz answers a merged release with the one that replaced it.
    found_id = release.get("musicbrainz_release_id") or release_id

    answer = refusal = None
    try:
        with get_db() as db:
            # G18: no rival can file the release between these reads and the insert.
            db.execute("BEGIN IMMEDIATE")
            loc_id = validated_location_id(db, location_id)
            holder = _release_holder(db, found_id)
            if holder is not None and not holder["ours"]:
                refusal = _release_taken()
            elif holder is None and provider_barcode:
                # A trashed one is left to the insert, which restores it.
                holder = db.execute(
                    "SELECT id AS item_id FROM items_live WHERE upc = ? AND media_type = ?",
                    (provider_barcode, media_type),
                ).fetchone()
            if refusal:
                pass  # answered below, once the write block has closed (G112)
            elif holder is not None:
                item_id = holder["item_id"]
                answer = item_add.answer_holder(
                    db, item_id, owned=bool(owned), location_id=loc_id)
            else:
                item_id = insert_release_item(
                    db, release, media_type=media_type, upc=provider_barcode,
                    location_id=loc_id, owned=bool(owned),
                )
    except UnknownLocationError:
        refusal = i18n.gettext("Selected location no longer exists")
    except ItemValueError as e:  # e.g. a barcode held by this household's Trash
        refusal = str(e)
    if refusal:
        return _add_refused(request, 400, refusal)
    if answer is not None:
        return _held_item_page(item_id, answer)

    restored = item_write.was_restored(item_id)
    # Artwork runs either way: `_apply_release_artwork` already refuses to
    # overwrite an existing cover, so a restored row keeps the user's and a
    # restored row that never had one still gets artwork.
    await _apply_bound_release_artwork(item_id, found_id)
    flag = "?restored=1" if restored else ""
    return RedirectResponse(f"/music/item/{item_id}{flag}", status_code=303)


@router.get("/music/item/{item_id}")
async def music_item_page(
    request: Request,
    item_id: RowId,
    restored: QueryInt = 0,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("music")),
):
    with get_db() as db:
        item = db.execute(
            "SELECT * FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        if not item or item["media_type"] not in MUSIC_MEDIA_TYPES:
            return RedirectResponse(f"/item/{item_id}", status_code=303)
        release = music_catalog.get_release(db, item_id)

    return _item_page(request, item, release, restored=bool(restored))


def _item_page(request, item, release, *, status_code=200, **context):
    return request.app.state.templates.TemplateResponse(
        request, "music_item.html",
        {"item": item, "release": release, "media_types": MEDIA_TYPES, **context},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


class _Refusal(NamedTuple):
    """Why a match goes no further. The caller answers with `_match_refused`
    after its `with get_db()` block has closed (G112)."""
    status_code: int
    sentence: str


def _match_item(db, request, item_id):
    # Request entry is not sufficient: the body, provider or writer lock can
    # take time. Resolve the original cookie/proxy again before private reads.
    identity = auth.identify(request)
    user = identity.user
    if (not user or identity.via != request.state.auth_via
            or user["role"] not in ("admin", "editor")
            or any(user[k] != request.state.user[k]
                   for k in ("id", "username", "token_version", "household_id"))
            or get_setting(db, features.setting_key("music")) == "0"):
        return _Refusal(403, i18n.gettext("Editor role required"))
    item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if not item or item["media_type"] not in MUSIC_MEDIA_TYPES:
        return _Refusal(404, i18n.gettext("Music release not found"))
    release = music_catalog.get_release(db, item_id)
    if release and release["musicbrainz_release_id"]:
        return _Refusal(409, i18n.gettext("This item already has a MusicBrainz release."))
    metadata = release or {
        "media": music_catalog.get_media(db, item_id),
        "identifiers": music_catalog.get_identifiers(db, item_id),
    }
    return item, release, music_match.fingerprint(user, item, metadata)


def _match_conflict(db, item, candidate):
    # The global unique slot includes Trash. Never restore or name its holder.
    if _release_holder(db, candidate["musicbrainz_release_id"]):
        return _release_taken()
    formats = {_infer_media_type({"media": [medium]}) for medium in candidate["media"]}
    formats.discard(None)
    if formats and item["media_type"] not in formats:
        return i18n.gettext("The release format does not match this item.")
    return None


def _changes(item, candidate):
    proposed = {
        "title": candidate["title"],
        "authors": candidate["artist_credit"],
        "publisher": candidate["label"],
        "publish_year": _year(candidate["release_date"]) or _year(candidate["first_release_date"]),
    }
    return {k: v for k, v in proposed.items() if v and v != item[k]}


@router.post("/api/music/items/{item_id}/match")
async def match_music_release(
    request: Request, item_id: RowId, release_id: str = Form(""),
    q: str = Form(""), artist: str = Form(""), barcode: str = Form(""),
    catalog_number: str = Form(""),
    _=Depends(require_role("editor")), __=Depends(require_feature("music")),
):
    """Search or preview a pressing. Neither action changes the catalogue."""
    with get_db() as db:
        initial = _match_item(db, request, item_id)
    if isinstance(initial, _Refusal):
        return _match_refused(request, item_id, initial)
    item, release, state = initial
    query = dict(q=q.strip()[:200], artist=artist.strip()[:200],
                 barcode=upc_svc.normalize_barcode(barcode[:64])[:32],
                 catalog_number=catalog_number.strip()[:100])
    if (release_id and not music_match.valid_id(release_id)) or (not release_id and not any(query.values())):
        return _item_refused(request, item_id, 400, i18n.gettext("Choose a release or enter a search term."))

    context = {"match_open": True, "query": None if release_id else query}
    try:
        async with asyncio.timeout(20), httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            if release_id:
                result = await musicbrainz.lookup_release(
                    release_id, client, max_bytes=music_match.MAX_RESPONSE, require_track_listing=True,
                )
            else:
                result = await musicbrainz.search_releases(
                    query["q"], client, artist=query["artist"], barcode=query["barcode"],
                    catalog_number=query["catalog_number"], limit=music_match.SEARCH_LIMIT,
                    max_bytes=music_match.MAX_RESPONSE,
                )
        if result.outcome == "rate_limited":
            context["match_error"] = i18n.gettext("MusicBrainz is rate-limiting requests. Try again shortly.")
        elif result.outcome == "no_match" or (result.found and not result.payload):
            context["match_error"] = i18n.gettext("No matching releases were found.")
        elif not result.found:
            context["match_error"] = i18n.gettext("Could not fetch this release from MusicBrainz")
        elif release_id:
            context["candidate"] = music_match.candidate(result.payload, expected_id=release_id)
        else:
            context["matches"] = [music_match.candidate(r) for r in result.payload[:music_match.SEARCH_LIMIT]]
    except TimeoutError:
        context["match_error"] = i18n.gettext("MusicBrainz could not be reached.")
    except musicbrainz.IncompleteTrackListing:
        context["match_error"] = i18n.gettext(
            "This release has no complete track listing on MusicBrainz, so it cannot be matched."
        )
    except (TypeError, ValueError, AttributeError):
        context["match_error"] = i18n.gettext("MusicBrainz returned invalid release details.")

    with get_db() as db:
        current = _match_item(db, request, item_id)
        refusal = None
        if isinstance(current, _Refusal):
            refusal = current
        elif current[2] != state:
            refusal = _stale_match()
        if refusal is None and (candidate := context.get("candidate")):
            context["match_error"] = _match_conflict(db, item, candidate)
            if not context["match_error"]:
                try:
                    context["changes"] = _changes(item, candidate)
                    context["review_media"] = music_catalog.media_for_review(candidate["media"])
                    context["review"] = music_match.sign(state, candidate)
                except ValueError:
                    context["match_error"] = i18n.gettext("MusicBrainz returned invalid release details.")
    if refusal:
        return _match_refused(request, item_id, refusal)
    return _item_page(request, item, release, **context)


def _stale_match():
    return _Refusal(409, i18n.gettext("This review is no longer valid. Review the release again."))


def _match_refused(request, item_id, refusal):
    """Somebody who signed out or lost the role meanwhile gets the bare 403: the
    item's page would show them a library they may have lost."""
    if refusal.status_code == 403:
        return HTMLResponse(refusal.sentence, status_code=403)
    return _item_refused(request, item_id, *refusal)


def _save_reviewed(db, request, item_id, key, review, fields):
    """Save the reviewed release under the caller's write lock, or say why not.
    A refusal has written nothing."""
    current = _match_item(db, request, item_id)
    if isinstance(current, _Refusal):
        return current
    item, _, state = current
    candidate = music_match.reviewed_release(key, review, state)
    if candidate is None:
        return _stale_match()
    conflict = _match_conflict(db, item, candidate)
    if conflict:
        return _Refusal(409, conflict)
    changes = _changes(item, candidate)
    if not set(fields) <= changes.keys():
        return _stale_match()
    if fields:
        update_item_fields(db, item_id, {k: changes[k] for k in fields})
    music_catalog.save_release(db, item_id, candidate)
    return None


@router.post("/api/music/items/{item_id}/match/save")
async def save_music_match(
    request: Request, item_id: RowId, review: str = Form(""), fields: list[str] = Form(default=[]),
    _=Depends(require_role("editor")), __=Depends(require_feature("music")),
):
    key = music_match.review_key()
    try:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            refusal = _save_reviewed(db, request, item_id, key, review, fields)
            saved = None if refusal else db.execute(
                "SELECT musicbrainz_release_id FROM music_releases WHERE item_id = ?", (item_id,)).fetchone()
    except (sqlite3.IntegrityError, ItemValueError):
        refusal = _Refusal(409, i18n.gettext("The release could not be saved. No changes were made."))
    if refusal:
        return _match_refused(request, item_id, refusal)
    # Save filed the complete release and its track list; only the cover is left.
    # It fills a missing cover and never replaces one.
    if saved and saved[0]:
        await _apply_release_artwork(item_id, saved[0])
    return next_page.say(
        request, RedirectResponse(f"/music/item/{item_id}", status_code=303), i18n.gettext("Saved"))


def _item_refused(request, item_id, status_code, sentence):
    """The item's page as it is now, with why nothing changed.

    An item that is gone or no longer music is `/music/item/{id}`'s to answer,
    whatever the sentence. Opens its own connection, so call it only after the
    write block has closed (G112).
    """
    with get_db() as db:
        item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
        release = music_catalog.get_release(db, item_id) if item else None
    if not item or item["media_type"] not in MUSIC_MEDIA_TYPES:
        return RedirectResponse(f"/music/item/{item_id}", status_code=303)
    return _item_page(request, item, release, status_code=status_code, refusal=sentence)


@router.post("/api/music/items/{item_id}/refresh")
async def refresh_music_release(
    request: Request,
    item_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("music")),
):
    with get_db() as db:
        item = db.execute(
            "SELECT * FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        release = music_catalog.get_release(db, item_id) if item else None
    release_id = release["musicbrainz_release_id"] if release else None
    if not item or item["media_type"] not in MUSIC_MEDIA_TYPES or not release_id:
        return _item_refused(
            request, item_id, 400, i18n.gettext("This item has no MusicBrainz release to refresh."))

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await musicbrainz.lookup_release(release_id, client)
    if not result.found:
        sentence = (i18n.gettext("MusicBrainz has no release with this id.")
                    if result.outcome == "no_match" else _provider_error(result))
        return _item_refused(request, item_id, 502, sentence)

    refreshed = result.payload
    # MusicBrainz answers a merged release with the one that replaced it.
    found_id = refreshed.get("musicbrainz_release_id") or release_id
    # Refresh replaces only the provider-owned release and track list. The
    # item's own title, artist, label and year stay as the editor left them:
    # a match lets the editor keep each one, and a refresh must not undo that.
    refusal = None
    with get_db() as db:
        # G18: the item and its release may have changed during the lookup.
        db.execute("BEGIN IMMEDIATE")
        item = db.execute(
            "SELECT * FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        release = music_catalog.get_release(db, item_id) if item else None
        # The first refusal stands, and nothing is saved over it (G81).
        if (not item or item["media_type"] not in MUSIC_MEDIA_TYPES or not release
                or release["musicbrainz_release_id"] != release_id):
            refusal = i18n.gettext("The release could not be saved. No changes were made.")
        else:
            holder = _release_holder(db, found_id)
            if holder is not None and holder["item_id"] != item_id:
                refusal = _release_taken()
            else:
                music_catalog.save_release(db, item_id, refreshed)
    if refusal:
        return _item_refused(request, item_id, 409, refusal)

    await _apply_release_artwork(item_id, found_id)
    return next_page.say(
        request, RedirectResponse(f"/music/item/{item_id}", status_code=303), i18n.gettext("Saved"))


def _panel_refused(status_code, sentence):
    """htmx loads the panel and shows no 4xx, so the sentence is a toast too (G145)."""
    return HTMLResponse(sentence, status_code=status_code,
                        headers={"HX-Trigger": items_common._toast_header(sentence, "error")})


@router.get("/api/music/items/{item_id}/discogs")
async def discogs_panel(
    request: Request,
    item_id: RowId,
    search: QueryInt = 0,
    details: QueryInt = 0,
    q: str = Query(""),
    artist: str = Query(""),
    barcode: str = Query(""),
    catalog_number: str = Query(""),
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("music")),
):
    """Render the optional exact-pressing panel for one MusicBrainz release."""
    with get_db() as db:
        item = db.execute(
            "SELECT * FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        release = music_catalog.get_release(db, item_id) if item else None
        token = get_setting(db, "discogs_token")
        selected_id = discogs_selection.get_selected_release_id(db, item_id)

    if not item or item["media_type"] not in MUSIC_MEDIA_TYPES or not release:
        return _panel_refused(404, i18n.gettext("Music release not found"))

    user = getattr(request.state, "user", None)
    # AuthMiddleware stores the current user as the same dict shape returned by
    # the authentication helpers. Keep role inspection consistent with the rest
    # of Shelf rather than treating it like an object.
    can_edit = bool(user and user.get("role") in ("admin", "editor"))
    if (search or details) and not can_edit:
        return _panel_refused(403, i18n.gettext("Editor role required"))

    fields = {
        "q": q.strip()[:200] or item["title"],
        "artist": artist.strip()[:200] or (item["authors"] or ""),
        "barcode": upc_svc.normalize_barcode(barcode)[:32]
        or upc_svc.normalize_barcode(item["upc"] or "")[:32],
        "catalog_number": catalog_number.strip()[:100]
        or (release.get("catalog_number") or ""),
    }
    results: list[dict] = []
    selected_release = None
    error = None

    if (search or details) and not token:
        error = i18n.gettext("Discogs is not configured. Add a token in Settings → Integrations.")
    elif search:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            result = await discogs.search_releases(
                fields["q"],
                client,
                token=token,
                artist=fields["artist"] or None,
                barcode=fields["barcode"] or None,
                catalog_number=fields["catalog_number"] or None,
                limit=20,
            )
        if result.found:
            results = result.payload or []
        else:
            error = _discogs_error(result)
    elif details and selected_id:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            result = await discogs.lookup_release(selected_id, client, token=token)
        if result.found:
            selected_release = result.payload
        else:
            error = _discogs_error(result)

    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/music_discogs.html",
        {
            "item": item,
            "release": release,
            "selected_id": selected_id,
            "selected_release": selected_release,
            "results": results,
            "error": error,
            "fields": fields,
            "configured": bool(token),
            "can_edit": can_edit,
        },
    )


@router.post("/api/music/items/{item_id}/discogs/select")
async def select_discogs_release(
    request: Request,
    item_id: RowId,
    release_id: str = Form(...),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("music")),
):
    """Validate and remember one concrete Discogs release for a music item."""
    with get_db() as db:
        item = db.execute(
            "SELECT * FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        release = music_catalog.get_release(db, item_id) if item else None
        token = get_setting(db, "discogs_token")
    if not item or item["media_type"] not in MUSIC_MEDIA_TYPES or not release:
        return _item_refused(request, item_id, 404, i18n.gettext("Music release not found"))
    if not token:
        return _item_refused(request, item_id, 400, i18n.gettext("Discogs is not configured"))

    try:
        candidate_id = int(release_id.strip())
    except (TypeError, ValueError):
        return _item_refused(request, item_id, 400, i18n.gettext("Invalid Discogs release id"))
    if candidate_id <= 0:
        return _item_refused(request, item_id, 400, i18n.gettext("Invalid Discogs release id"))

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await discogs.lookup_release(candidate_id, client, token=token)
    if not result.found:
        return _item_refused(request, item_id, 502, _discogs_error(result))

    concrete_id = (result.payload or {}).get("discogs_release_id")
    if not concrete_id:
        return _item_refused(request, item_id, 502, i18n.gettext("Discogs did not return a concrete release"))

    refusal = None
    with get_db() as db:
        # G18: the item and its release may have changed during the lookup.
        db.execute("BEGIN IMMEDIATE")
        item = db.execute(
            "SELECT media_type FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        now = music_catalog.get_release(db, item_id) if item else None
        if not item or item["media_type"] not in MUSIC_MEDIA_TYPES or not now:
            refusal = 404, i18n.gettext("Music release not found")
        elif now["musicbrainz_release_id"] != release["musicbrainz_release_id"]:
            refusal = 409, i18n.gettext("The release could not be saved. No changes were made.")
        else:
            discogs_selection.set_selected_release_id(db, item_id, concrete_id)
    if refusal:
        return _item_refused(request, item_id, *refusal)
    return next_page.say(
        request, RedirectResponse(f"/music/item/{item_id}", status_code=303), i18n.gettext("Saved"))


@router.post("/api/music/items/{item_id}/discogs/clear")
async def clear_discogs_release(
    request: Request,
    item_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("music")),
):
    """Remove only the optional Discogs pressing selection."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: the check and the write see one state
        item = db.execute(
            "SELECT id, media_type FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        is_music = item and item["media_type"] in MUSIC_MEDIA_TYPES
        if is_music:
            discogs_selection.clear_selected_release_id(db, item_id)
    if not is_music:
        return _item_refused(request, item_id, 404, i18n.gettext("Music release not found"))
    return next_page.say(
        request, RedirectResponse(f"/music/item/{item_id}", status_code=303), i18n.gettext("Saved"))
