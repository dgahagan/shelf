"""Catalogue search-and-add: video games (IGDB), books, DVDs/Blu-rays (TMDb).

Split out of `app/routers/items.py` (Lever 5). These are the "search a
provider by title, then add the chosen result" flows, plus the UPC scan paths
that feed them. Shared helpers live in `items_common`; import the module and
call through it so tests can patch.
"""

import logging
import sqlite3

import httpx

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from app.row_ids import FormInt, RowId, StoredInt
from app import config as app_config
from app import i18n, numbers
from app.auth import require_role
from app.config import HTTP_TIMEOUT, MEDIA_TYPES, canonical_media_type
from app.database import get_db, get_game_platforms, get_setting
from app.routers import items_board_games, items_common, items_film_scan
from app.services import audnexus, covers, igdb, item_add, item_write, openlibrary, restore_report, scan_outcome, title_lookup, tmdb
from app.services import tags as tags_svc
from app.services import isbn as isbn_svc
from app.services import upc as upc_svc
from app.services.item_write import ItemValueError, insert_item, update_item_fields, validated_location_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")


def _closest_by_year(rows, year):
    """The held row a title-only add most likely means, or None when there is none.

    The same year first, then a row with no year, then any other. Among equals
    an owned one, so a second wish is not bought while one is already owned.
    """
    def rank(row):
        if not row["publish_year"]:
            fit = 1
        else:
            fit = 0 if year and item_add.years_agree(row["publish_year"], year) else 2
        return fit, not row["owned"], row["id"]

    return min(rows, key=rank, default=None)


def _answer_title_match(db, existing, year, location_id, *, owned: bool) -> bool:
    """Apply an add to a game or DVD matched by title; True when it bought a wish.

    `owned` is False in Wishlist mode, which changes nothing.

    A year that contradicts means it may be another title, so nothing is written.
    """
    if not item_add.years_agree(existing["publish_year"], year):
        return False
    return item_add.answer_holder(db, existing["id"], owned=owned, location_id=location_id).bought


@router.get("/games/search")
async def search_games(
    request: Request,
    q: str = "",
    platform: str = "",
    _=Depends(require_role("editor")),
):
    """Search IGDB for video games by title + optional platform. Returns HTMX fragment."""
    templates = request.app.state.templates
    if not q.strip():
        return HTMLResponse("")

    with get_db() as db:
        igdb_id = get_setting(db, "igdb_client_id")
        igdb_secret = get_setting(db, "igdb_client_secret")

    if not igdb_id or not igdb_secret:
        return HTMLResponse(
            '<p class="text-sm text-shelf-error">IGDB credentials not configured. '
            'Add them in <a href="' + app_config.BASE_PATH + '/settings" class="text-shelf-accent2 underline">Settings</a>.</p>'
        )

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await igdb.search_games(
            q.strip(), igdb_id, igdb_secret, client,
            platform=platform or None, limit=10,
        )
    results = result.payload or []
    search_status = scan_outcome.not_found_status(result)
    search_provider = scan_outcome.provider_label(result)

    return templates.TemplateResponse(
        request, "fragments/game_search_results.html",
        {
            "results": results, "platform": platform, "query": q.strip(),
            "search_status": search_status, "search_provider": search_provider,
        },
    )

@router.post("/games/add")
async def add_game_from_search(
    request: Request,
    igdb_id: FormInt,
    platform: str = Form(""),
    location_id: StoredInt | None = Form(None),
    mode: str = Form("add"),
    tags: str = Form(""),
    reading_status: str = Form(""),
    _=Depends(require_role("editor")),
):
    """Add a video game to the collection from an IGDB search result.

    In Wishlist mode a new game goes on the wishlist, and one already held is
    left as it is.
    """
    templates = request.app.state.templates
    mode = "wishlist" if mode == "wishlist" else "add"

    platform = (platform or "").strip()
    with get_db() as db:
        valid_platforms = get_game_platforms(db)
    if platform and platform not in valid_platforms:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": "",
             "message": i18n.gettext("Unrecognised game platform — pick one and try again")},
        )
    platform_val = platform or None

    with get_db() as db:
        client_id = get_setting(db, "igdb_client_id")
        client_secret = get_setting(db, "igdb_client_secret")

    if not client_id or not client_secret:
        return HTMLResponse('<p class="text-sm text-shelf-error">IGDB not configured.</p>')

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        metadata = await igdb.lookup_game(igdb_id, client_id, client_secret, client)

    if not metadata:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": "", "message": i18n.gettext("Failed to fetch game details from IGDB")},
        )

    # The funnel's own <=0-is-no-location rule applies on write; no need to
    # pre-map the sentinel here (#54).
    loc_id = location_id

    # --- Duplicate check, under the write lock (G18).
    #
    # This used to be a standalone pre-check block, read before the insert
    # block ever took the lock — a rival Add click had the whole IGDB
    # round-trip above to commit the same (title, platform) row in between.
    # BEGIN IMMEDIATE must be this block's first statement, above the guard
    # query, so the check and the insert see one consistent state.
    existing = None
    bought = False
    item_id = None
    value_error = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = _closest_by_year(db.execute(
            "SELECT id, title, publish_year, owned FROM items_live "
            "WHERE title = ? AND media_type = 'video_game' AND platform IS ?",
            (metadata["title"], platform_val),
        ).fetchall(), metadata.get("publish_year"))
        if existing is not None:
            bought = _answer_title_match(db, existing, metadata.get("publish_year"), loc_id,
                                         owned=mode != "wishlist")
        else:
            # location_id is the funnel's to check (#54): insert_item raises
            # ItemValueError and the card carries its message. Rendered after
            # the block so nothing runs under the write.
            try:
                with tags_svc.default_tags(tags), \
                     item_write.default_reading_status(reading_status):
                    item_id = insert_item(
                        db,
                        title=metadata["title"],
                        description=metadata.get("description"),
                        media_type="video_game",
                        publisher=metadata.get("publisher"),
                        publish_year=metadata.get("publish_year"),
                        series_name=metadata.get("series_name"),
                        platform=platform_val,
                        location_id=loc_id,
                        source="igdb",
                        owned=0 if mode == "wishlist" else 1,
                        wishlisted=(mode == "wishlist"),
                    )
            except ItemValueError as e:
                value_error = str(e)

    # _log_scan opens its own connection, so it must run outside the write
    # transaction above or it blocks on the lock that block still holds.
    if value_error:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": "", "message": value_error},
        )
    if existing:
        return items_common._duplicate_card(request, templates, "", "video_game", existing, bought, mode)

    # Download cover
    cover_path = None
    if metadata.get("cover_url"):
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            cover_path = await covers._download_to_item(item_id, metadata["cover_url"], client)
        if cover_path:
            with get_db() as db:
                covers.set_item_cover(db, item_id, cover_path, touch=False)

    status = "wishlisted" if mode == "wishlist" else "added"
    items_common._log_scan("", "video_game", status, item_id, mode)

    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {
            "status": status, "isbn": "", "title": metadata["title"],
            "authors": metadata.get("developer"),
            "cover_path": cover_path, "item_id": item_id,
            "source": "igdb", "media_type_label": i18n.gettext("Video Game"), "media_type": "video_game",
        },
    )
    resp.headers["HX-Trigger"] = items_common._added_toast(metadata["title"], status, mode)
    return resp

@router.get("/title-search")
async def title_search(
    request: Request,
    q: str = "",
    media_type: str = "book",
    platform: str = "",
    _=Depends(require_role("editor")),
):
    """Unified title search — routes to the right backend based on media type."""
    if not q.strip():
        return HTMLResponse("")
    media_type = canonical_media_type(media_type)
    if media_type == "video_game":
        return await search_games(request, q=q, platform=platform, _=_)
    if media_type == "dvd":
        return await search_dvds(request, q=q, _=_)
    if media_type == "board_game":
        return await items_board_games.search_board_games(request, q=q, _=_)
    # The `auto` guard. `scan.html`'s hx-include carries #media-type here, so once
    # Auto is in that picker this route receives `auto` — and there is no
    # barcode on this path, so `auto` has nothing to mean. Resolve it (and any
    # other out-of-set value) to a concrete type *before* dispatching, so the
    # fragment's hidden field carries something the add route will accept.
    if not items_common.is_valid_media_type(media_type):
        media_type = "book"
    return await search_books(request, q=q, media_type=media_type, _=_)

@router.get("/books/search")
async def search_books(
    request: Request,
    q: str = "",
    media_type: str = "book",
    _=Depends(require_role("editor")),
):
    """Search Open Library for books by title. Returns HTMX fragment."""
    templates = request.app.state.templates
    if not q.strip():
        return HTMLResponse("")
    # The fragment renders this straight into the add form's hidden field,
    # so a retired value would otherwise ride back out to the client.
    media_type = canonical_media_type(media_type)

    with get_db() as db:
        search_lang = get_setting(db, "metadata_search_lang") or "en"

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await openlibrary.search_books(q.strip(), client, limit=10, lang=search_lang)
        results = result.payload or []

    search_status = scan_outcome.not_found_status(result)
    search_provider = scan_outcome.provider_label(result)

    return templates.TemplateResponse(
        request, "fragments/book_search_results.html",
        {
            "results": results, "media_type": media_type, "query": q.strip(),
            "search_status": search_status, "search_provider": search_provider,
        },
    )

@router.post("/books/add")
async def add_book_from_search(
    request: Request,
    isbn: str = Form(...),
    media_type: str = Form("book"),
    location_id: StoredInt | None = Form(None),
    mode: str = Form("add"),
    tags: str = Form(""),
    reading_status: str = Form(""),
    _=Depends(require_role("editor")),
):
    """Add a book to the collection from a title search result (by ISBN).

    In Wishlist mode a new book goes on the wishlist, and one already held is
    left as it is. One in Trash comes back on the wishlist unless it was owned.
    """
    templates = request.app.state.templates
    mode = "wishlist" if mode == "wishlist" else "add"
    media_type = canonical_media_type(media_type)
    # The `auto` guard, kept in front of the lookup below so a bad value never
    # costs a provider call; the funnel checks the value again on the save.
    if not items_common.is_valid_media_type(media_type):
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": isbn.strip(),
             "message": i18n.gettext("Unrecognised media type — pick one and try again")},
        )
    # Check digit before the lookup, as `/api/scan`'s add branch does (#54).
    # The number goes in as typed: `to_isbn13` computes a fresh check digit
    # for an ISBN-10, so a wrong one would pass.
    pair = isbn_svc.canonical_isbn_pair(isbn)
    if pair is None:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": isbn, "message": i18n.gettext("Invalid ISBN")},
        )
    isbn13 = pair[0]

    # Check duplicate, and refuse a stale location before the lookup too.
    location_error = None
    bought = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: a held wish is bought below
        try:
            location_id = validated_location_id(db, location_id)
        except ItemValueError as e:
            location_error = str(e)
        existing = db.execute(
            "SELECT id, title FROM items_live WHERE isbn = ? AND media_type = ?",
            (isbn13, media_type),
        ).fetchone()
        if existing and mode == "wishlist":
            location_error = location_id = None  # a held wish uses no shelf
        if existing and not location_error:
            bought = item_add.answer_holder(
                db, existing["id"], owned=mode != "wishlist", location_id=location_id).bought
    if location_error:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": isbn13, "message": location_error},
        )
    if existing:
        return items_common._duplicate_card(request, templates, isbn13, media_type, existing, bought, mode)

    with get_db() as db:
        hc_token = get_setting(db, "hardcover_token") or None
        google_api_key = get_setting(db, "google_books_api_key") or None

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        # *Add by ISBN* has no scan card to render the cascade's state on —
        # deliberate, not an oversight — but its scan-log row still tells a
        # provider 5xx (`error`) from a genuine miss (#190).
        metadata, source, hc_ids, cascade = await items_common._lookup_metadata(
            isbn13, hc_token, client, google_api_key=google_api_key
        )

        if not metadata:
            state = scan_outcome.not_found_status(cascade)
            items_common._log_scan(isbn13, media_type, "error" if state == "unavailable" else "not_found", mode=mode)
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {"status": "error", "isbn": isbn13, "message": i18n.gettext("Could not fetch metadata for this ISBN")},
            )

        try:
            with tags_svc.default_tags(tags), \
                 item_write.default_reading_status(reading_status):
                item_id = items_common._save_item(metadata, isbn13, media_type, location_id, source, hc_ids,
                                                  owned=mode != "wishlist")
        except sqlite3.IntegrityError:
            # A rival add (this same route, or a scan of the same ISBN) can
            # win the insert during this request's own metadata lookup — the
            # same race the duplicate check above defends against before the
            # lookup starts. Re-run it rather than let the UNIQUE violation
            # reach the caller as a 500 (F-BUG-1).
            with get_db() as db:
                db.execute("BEGIN IMMEDIATE")
                existing = db.execute(
                    "SELECT id, title FROM items_live WHERE isbn = ? AND media_type = ?",
                    (isbn13, media_type),
                ).fetchone()
                if existing:
                    bought = item_add.answer_holder(
                        db, existing["id"], owned=mode != "wishlist", location_id=location_id).bought
            if existing is None:
                raise
            return items_common._duplicate_card(request, templates, isbn13, media_type, existing, bought, mode)
        except ItemValueError as e:
            # A reading_status outside READING_STATUSES raises on block entry,
            # before any insert, so nothing was filed.
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {"status": "error", "isbn": isbn13, "message": str(e)},
            )

        # Cover kept: skip the download entirely on a restored row that
        # already has one — a skipped download is also a skipped outbound
        # call for a cover we would then discard (claude-R8).
        cover_path = None
        if not restore_report.keeps_stored_cover(item_id):
            hc_cover = metadata.get("cover_url") if source == "hardcover" else hc_ids.get("cover_url")
            cover_path = await covers.download_cover(
                item_id, isbn13,
                metadata.get("cover_url") if source != "hardcover" else None,
                metadata.get("cover_id"), client,
                hardcover_cover_url=hc_cover,
            )
            if cover_path:
                with get_db() as db:
                    covers.set_item_cover(db, item_id, cover_path, touch=False)

    status = restore_report.restored_status(item_id, "wishlisted" if mode == "wishlist" else "added")
    items_common._log_scan(isbn13, media_type, status, item_id, mode)
    card = {"title": metadata["title"], "authors": metadata.get("authors"),
            "cover_path": cover_path}
    if status == "restored":  # empty when it went back to Trash meanwhile
        card = restore_report.restored_card(item_id) or card

    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {
            "status": status, "isbn": isbn13,
            **card,
            "item_id": item_id, "source": source,
            "media_type_label": i18n.gettext(MEDIA_TYPES.get(media_type, media_type)), "media_type": media_type,
        },
    )
    # A restored book keeps its stored title, so the toast names the card's (G291).
    resp.headers["HX-Trigger"] = items_common._added_toast(card["title"], status, mode)
    return resp

@router.get("/dvds/search")
async def search_dvds(
    request: Request,
    q: str = "",
    _=Depends(require_role("editor")),
):
    """Search TMDb for movies by title. Returns HTMX fragment."""
    templates = request.app.state.templates
    if not q.strip():
        return HTMLResponse("")

    with get_db() as db:
        tmdb_key = get_setting(db, "tmdb_api_key")

    if not tmdb_key:
        return _tmdb_not_configured()

    # Films and TV are separate lookups: a failure of one is that group's
    # notice and never hides the other (G65).
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await tmdb.search_movies(q.strip(), tmdb_key, client, limit=10)
        tv_result = await tmdb.search_tv(q.strip(), tmdb_key, client, limit=10)

    return templates.TemplateResponse(
        request, "fragments/dvd_search_results.html",
        {
            "results": result.payload or [], "query": q.strip(),
            "search_status": scan_outcome.not_found_status(result),
            "search_provider": scan_outcome.provider_label(result),
            "tv_results": tv_result.payload or [],
            "tv_status": scan_outcome.not_found_status(tv_result),
            "tv_provider": scan_outcome.provider_label(tv_result),
        },
    )

def _tmdb_not_configured() -> HTMLResponse:
    return HTMLResponse(
        '<p class="text-sm text-shelf-error">TMDb API key not configured. '
        'Add it in <a href="' + app_config.BASE_PATH + '/settings" class="text-shelf-accent2 underline">Settings</a>.</p>'
    )

@router.get("/dvds/tv/{tv_id}/seasons")
async def tv_seasons(
    request: Request,
    tv_id: RowId,
    _=Depends(require_role("editor")),
):
    """One TV series' seasons plus the whole series, as Add rows (HTMX fragment).

    Reuses the title-search row markup (no `query`, no `from_scan`). Always 200:
    a failure is a notice in the fragment (G145).
    """
    with get_db() as db:
        tmdb_key = get_setting(db, "tmdb_api_key")
    if not tmdb_key:
        return _tmdb_not_configured()

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await tmdb.tv_details(tv_id, tmdb_key, client)

    ctx = {}
    if result.found:
        ctx["results"] = title_lookup.tv_rows(result.payload)
    else:
        ctx["search_status"] = scan_outcome.not_found_status(result)
        ctx["search_provider"] = scan_outcome.provider_label(result)
        # `no_match` has no status arm (G65); say so rather than render nothing.
        ctx["seasons_missing"] = ctx["search_status"] is None
    return request.app.state.templates.TemplateResponse(
        request, "fragments/dvd_search_results.html", ctx,
    )

@router.post("/dvds/add")
async def add_dvd_from_search(
    request: Request,
    title: str = Form(...),
    tmdb_id: FormInt = 0,
    description: str = Form(""),
    publish_year: str = Form(""),
    cover_url: str = Form(""),
    location_id: StoredInt | None = Form(None),
    upc: str = Form(""),
    mode: str = Form("add"),
    tags: str = Form(""),
    reading_status: str = Form(""),
    kind: str = Form("movie"),
    season_number: str = Form(""),
    disc_format: str = Form(""),
    _=Depends(require_role("editor")),
):
    """Add a DVD/Blu-ray to the collection from a TMDb search result.

    With a barcode (a scan's choice card) the pick files through
    `items_film_scan.pick_film`: deduped on the barcode, no toast (G62).
    `disc_format` comes from the barcode's title, so a title search ignores it.

    In Wishlist mode a new title goes on the wishlist, and one already held is
    left as it is.
    """
    templates = request.app.state.templates

    if upc.strip() and upc_svc.detect_barcode_type(upc) == "upc":
        return await items_film_scan.pick_film(
            request, templates, tmdb_id=tmdb_id, title=title, description=description,
            publish_year=publish_year, cover_url=cover_url, upc=upc, location_id=location_id,
            mode=mode, tags=tags, reading_status=reading_status,
            kind=kind, season_number=season_number, disc_format=disc_format)

    mode = "wishlist" if mode == "wishlist" else "add"
    kind = items_film_scan.normalise_kind(kind)
    season = None
    if kind == "season":
        season = items_film_scan.parse_season_number(season_number)
        if season is None:
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {"status": "error", "isbn": "",
                 "message": i18n.gettext("Choose the season again")},
            )

    authors = duration_mins = None
    if tmdb_id > 0:
        with get_db() as db:
            tmdb_key = get_setting(db, "tmdb_api_key")
        if tmdb_key and kind == "movie":
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                details = await tmdb.movie_details(tmdb_id, tmdb_key, client)
            if details.found and isinstance(details.payload, dict):
                d = details.payload
                title = d.get("title") or title
                description = d.get("description") or description
                publish_year = str(d.get("publish_year") or publish_year)
                cover_url = d.get("cover_url") or cover_url
                authors = d.get("directors")
                duration_mins = d.get("duration_mins")
        elif tmdb_key:
            year_raw = (publish_year or "").strip()
            base = {
                "title": (title or "").strip(), "description": description or None,
                "publish_year": numbers.whole(year_raw, 0),
                "cover_url": cover_url or None, "authors": None, "duration_mins": None,
            }
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                meta = await title_lookup.tv_metadata(
                    kind, tmdb_id, season, base, client, api_key=tmdb_key)
            title = meta.get("title") or title
            description = meta.get("description") or description
            publish_year = str(meta.get("publish_year") or publish_year)
            cover_url = meta.get("cover_url") or cover_url
            authors = meta.get("authors")
            duration_mins = meta.get("duration_mins")

    title = (title or "").strip()
    if not title:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": "", "message": i18n.gettext("Title is required")},
        )

    publish_year = (publish_year or "").strip()
    if publish_year:
        year = numbers.whole(publish_year, 0)
        if year is None:
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {"status": "error", "isbn": "", "message": i18n.gettext("Invalid publish year")},
            )
    else:
        year = None

    # The funnel's own <=0-is-no-location rule applies on write; no need to
    # pre-map the sentinel here (#54).
    loc_id = location_id

    # --- Duplicate check, under the write lock (G18).
    #
    # This used to be a standalone pre-check block, read before the insert
    # block ever took the lock — a rival Add click had the whole window
    # above to commit the same title row in between. BEGIN IMMEDIATE must be
    # this block's first statement, above the guard query, so the check and
    # the insert see one consistent state.
    existing = None
    bought = False
    item_id = None
    value_error = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = _closest_by_year(db.execute(
            "SELECT id, title, publish_year, owned FROM items_live "
            "WHERE title = ? AND media_type = 'dvd'",
            (title,),
        ).fetchall(), year)
        if existing is not None:
            bought = _answer_title_match(db, existing, year, loc_id, owned=mode != "wishlist")
        else:
            # location_id is the funnel's to check (#54): insert_item raises
            # ItemValueError and the card carries its message. Rendered after
            # the block so nothing runs under the write.
            try:
                with tags_svc.default_tags(tags), \
                     item_write.default_reading_status(reading_status):
                    item_id = insert_item(
                        db,
                        title=title,
                        description=description or None,
                        media_type="dvd",
                        publish_year=year,
                        authors=authors,
                        duration_mins=duration_mins,
                        location_id=loc_id,
                        source="tmdb",
                        owned=0 if mode == "wishlist" else 1,
                        wishlisted=(mode == "wishlist"),
                    )
            except ItemValueError as e:
                value_error = str(e)

    # _log_scan opens its own connection, so it must run outside the write
    # transaction above or it blocks on the lock that block still holds.
    if value_error:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": "", "message": value_error},
        )
    if existing:
        return items_common._duplicate_card(request, templates, "", "dvd", existing, bought, mode)

    # Download cover
    cover_path = None
    if cover_url:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            cover_path = await covers._download_to_item(item_id, cover_url, client)
        if cover_path:
            with get_db() as db:
                covers.set_item_cover(db, item_id, cover_path, touch=False)

    status = "wishlisted" if mode == "wishlist" else "added"
    items_common._log_scan("", "dvd", status, item_id, mode)

    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {
            "status": status, "isbn": "", "title": title,
            "cover_path": cover_path, "item_id": item_id,
            "source": "tmdb", "media_type_label": i18n.gettext("DVD / Blu-ray"), "media_type": "dvd",
        },
    )
    resp.headers["HX-Trigger"] = items_common._added_toast(title, status, mode)
    return resp


@router.post("/items/{item_id}/fill-from-audible")
async def fill_from_audible(request: Request, item_id: RowId, _=Depends(require_role("editor"))):
    """Fill an audiobook's empty fields from the Audible catalogue, by ASIN.

    Never overwrites. Every outcome the user can act on answers 200 with an
    inline message (G145); only a missing item is a 404 with a toast.
    """
    with get_db() as db:
        item = db.execute(
            f"SELECT id, media_type, asin, {', '.join(audnexus.FILL_FIELDS)} "
            "FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
    if not item:
        return HTMLResponse("", status_code=404, headers={
            "HX-Trigger": items_common._toast_header(i18n.gettext("Item not found"), "error")})

    def answer(outcome: str, message: str, link: bool = False):
        return request.app.state.templates.TemplateResponse(
            request, "fragments/audnexus_fill_result.html",
            {"outcome": outcome, "message": message, "item_id": item_id, "link": link})

    asin = (item["asin"] or "").strip()
    if item["media_type"] != "audiobook" or not asin:
        return answer("no_asin", i18n.gettext("This item has no ASIN to look up."))

    region = audnexus.region()  # after the read block closes (G112)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await audnexus.lookup(asin, client, region=region)

    if result.outcome == "no_match":
        return answer("no_match", i18n.gettext(
            "Not in the Audible catalogue for the %(region)s marketplace. "
            "Check Settings → Library → Audible marketplace.")
            % {"region": i18n.gettext(audnexus.REGIONS[region])})
    if result.outcome == "rate_limited":
        return answer("rate_limited", i18n.gettext(
            "The Audible catalogue is rate-limiting requests. Try again in a minute."))
    if not result.found:
        return answer("transport_failed", i18n.gettext(
            "Could not reach the Audible catalogue (Audnexus)."))

    fields = audnexus.blank_fields(item, result.payload)
    if not fields:
        return answer("nothing", i18n.gettext(
            "Nothing to fill — every detail Audible has is already set."))
    try:
        with get_db() as db:
            update_item_fields(db, item_id, fields)
    except ItemValueError as e:
        return answer("invalid", i18n.gettext(
            "Audible's details could not be saved: %(error)s") % {"error": str(e)})
    return answer("filled", i18n.ngettext(
        "Filled %(count)s field from Audible: %(fields)s.",
        "Filled %(count)s fields from Audible: %(fields)s.", len(fields))
        % {"count": len(fields),
           "fields": ", ".join(i18n.gettext(audnexus.FILL_LABELS[f]) for f in fields)},
        link=True)
