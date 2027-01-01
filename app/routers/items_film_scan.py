"""Film: the tail of a UPC scan once it is not a game (issue #252).

Entered from `items_common._scan_upc` at one point: after the barcode-only
duplicate check, the board-game and music routes, the one UPC Item DB lookup
and detection, and the video-game fork have all passed the scan on. What is
left is everything that files a film, or a type that files like one:

1. **Hardware decline.** A recognised console is filed under its cleaned
   title and nobody is asked. The ladder would climb to "PlayStation", and
   TMDb answers that with a confident match for another film (#43, G46).
2. **No-provider types.** A type with no metadata provider is filed under its
   cleaned title with no outbound request (#44).
3. **The TMDb ladder.** `upcitemdb.search_queries`' rungs, through
   `title_lookup.film_ladder`. Exactly one film whose title agrees with the
   whole cleaned title is filed, with its director and runtime from
   `tmdb.movie_details`. Anything doubtful answers the `film_choice` card
   (`fragments/dvd_search_results.html` with `from_scan`) and files nothing
   (#252). A failure is a `ProviderResult`, never a raise (G47); the card
   carries it as a state, and the copy lives in the template (G58).
   **TV (#276).** The ladder always runs first. A title that
   `upcitemdb.season_marker` recognises ("… - Season 1", "The Complete
   Series") then goes to `title_lookup.tv_match`: its pick (a season or the
   whole series) is filed as is, and the card projects from the TV search's
   record. With no TV pick the film pick is **demoted**: the card lists the TV
   rows, then the ladder's films, each `(kind, tmdb_id, season_number)` once.
   An unmarked title never files a series (a film sharing a series' name is
   the common case, G46): only a ladder that ends with choices or misses
   outright asks `title_lookup.tv_unmarked_rows`, whose series join the card
   after the films. A ladder that failed (`rejected`, `rate_limited`,
   `transport_failed`) asks no TV search on an unmarked title. A TV record
   that is not `found` never replaces the ladder's record and never hides a
   film row.
4. **The media-type guard and the filed card** (`file_film`). The
   media_type-keyed duplicate check runs under the write lock beside the
   insert, so a rival scan that committed during the lookup gets the
   duplicate card, promoted off the wishlist there too (G18, G100).

It left `items_common.py` because that module was at its size cap (G67) and
the film work adds to exactly this tail. The move was verbatim.

Like every item router, this module calls `items_common` and the services
through their module objects so tests can patch them (G37). It declares no
router: the scan entry stays `/api/scan`.
"""

import logging
import sqlite3

import httpx
from fastapi import Request

from app import i18n, numbers
from app.config import BOOK_MEDIA_TYPES, HTTP_TIMEOUT, MEDIA_TYPES, canonical_media_type
from app.database import get_db, get_setting
from app.routers import items_common, items_scan_modes, scan_check
from app.services import (
    covers, item_write, provider_result, restore_report, scan_outcome, title_lookup, tmdb, upcitemdb,
)
from app.services import disc_format as disc_formats
from app.services import tags as tags_svc
from app.services import upc as upc_svc
from app.services.item_write import ItemValueError, insert_item

logger = logging.getLogger(__name__)


async def scan_film(request: Request, templates, *, upc_norm: str, upc_key: str, product, product_result,
                    media_type: str, detection, detect_reason, detect_overrode,
                    location_id: int | None, mode: str, pick: str | None = None):
    """File a scanned film (or hardware, or a no-provider type) — the tail of `_scan_upc`."""
    # A recognised console: file it, ask nobody. The ladder below climbs to
    # "PlayStation", which TMDb answers with a confident match for another
    # film (#43; `G46` — missing enrichment is recoverable, wrong is not).
    # Below the fork, not above: hardware always resolves to `dvd`, so
    # threading this into `_scan_upc_game` gives it no consumer (`G47`).
    is_hardware = detection.signal == "hardware"

    # A type with no metadata provider is filed under its cleaned title with no
    # outbound request (#44). Music forks above (#251); only a titleless miss lands here.
    no_metadata_provider = media_type not in items_common.UPC_METADATA_PROVIDERS

    # The discs the retail title names, read before `film_queries` strips the
    # tags. "Blu-ray" on a console is a feature, and the scan's type pick is one
    # choice for every disc format, so neither is evidence.
    disc_format = None
    if media_type == "dvd" and not is_hardware:
        disc_format = disc_formats.from_title((product or {}).get("title"))

    # Get TMDb API key
    with get_db() as db:
        tmdb_key = get_setting(db, "tmdb_api_key")

    metadata = None
    # Seeded, not left unset: the ladder below runs only when a key is
    # configured and the type has a provider, so this is what the card
    # projects from when it does not.
    tmdb_result = provider_result.no_credential("tmdb")
    # A 200 can still carry a missing, blank or format-only title ("[DVD]"),
    # which normalises to no queries at all. That is a not_found, not an index
    # error on queries[0].
    queries: list[str] = upcitemdb.film_queries((product or {}).get("title") or "")
    if queries and tmdb_key and not no_metadata_provider and not is_hardware:
        # No transport handler here, deliberately: `title_lookup.film_ladder`
        # returns `transport_failed` as a `ProviderResult`, never a raise, so
        # a handler here would be dead code that reads as live (`G47`). A TMDb
        # 5xx renders the result card's `unavailable` arm (#190); the
        # connectivity card is the product lookup's.
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            # Agreement is against the whole cleaned title, never the rung
            # that answered (#252). `match.result` is the record the card
            # projects from; its payload is the rung's list, unwrapped once
            # inside `film_ladder` into `pick` / `choices` (G45, G74).
            match = await title_lookup.film_ladder(
                queries, (product or {}).get("title") or "", client, api_key=tmdb_key,
            )
            tmdb_result = match.result
            if tmdb_result.outcome == "rejected":
                # The item is still filed, title-only, as before.
                logger.warning(
                    "TMDb rejected the configured key for UPC %s — filing title only",
                    upc_norm,
                )
            marker = upcitemdb.season_marker(queries[0])
            choices: list[dict] = []
            if marker is not None and tmdb_result.outcome not in (
                    "rejected", "rate_limited", "transport_failed"):
                # A failed ladder asks nothing more (as the unmarked branch).
                # A season box (#276). The ladder's films stay legitimate card
                # rows, but its pick is demoted: on a marked title only a TV
                # pick files. `tv.pick` is the complete filing dict (R2), so
                # no `_film_metadata`; the card projects from the TV search's
                # record (R1). A TV record that is not `found` changes nothing.
                series, number, complete = marker
                tv = await title_lookup.tv_match(
                    series, number, complete, client, api_key=tmdb_key,
                    raw_title=(product or {}).get("title") or "",
                )
                if tv.pick is not None:
                    metadata = tv.pick
                    tmdb_result = tv.result
                else:
                    # `match.choices` already leads with the ladder's pick.
                    choices = _merge_rows(tv.choices, match.choices)
            elif match.pick is not None:
                # An unmarked pick files exactly as before, with no TV request.
                metadata = await _film_metadata(match.pick, tmdb_key, client)
            elif match.choices or tmdb_result.outcome == "no_match":
                # Doubtful or missed: offer TMDb's series too, choice-only
                # (design § 3, G46). A failed ladder asks nothing more: the
                # same key would fail the same way.
                tv = await title_lookup.tv_unmarked_rows(queries[0], client, api_key=tmdb_key)
                choices = _merge_rows(match.choices, tv.choices)
            if choices:
                # Doubtful: TMDb answered, but not with exactly one title that
                # is this disc's. Ask; never file `[0]` (G74, G46). Nothing is
                # filed, so nothing is logged (G65).
                return _choice_card(
                    request, templates, upc_norm=upc_norm, choices=choices,
                    fallback_title=queries[0], location_id=location_id, mode=mode,
                    disc_format=disc_format,
                )

    if not queries:
        in_trash = items_scan_modes.unnamed_in_trash(request, templates, upc_norm, None, mode)
        if in_trash is not None:
            return in_trash
        # A 429 on the *product* lookup lands here, not on the ladder below:
        # `upcitemdb.lookup`'s payload is None for any non-200, so there is no
        # title to build a query from and this branch returns before `enrich_status`
        # is ever computed. Without the state below, a rate-limited barcode is
        # rendered as an unknown one — the same dishonesty as #44, one phase
        # earlier. The `not_found` card renders it beside the message.
        state = scan_outcome.not_found_status(product_result)
        # No record at all (not found, 429, 5xx): detection had only the barcode
        # and the pick, and a book pick must not turn into a DVD on the card.
        # A record with a blank or format-only title keeps detection's answer.
        picked = canonical_media_type(pick)
        if not product and picked in BOOK_MEDIA_TYPES:
            media_type = picked
        items_common._log_scan(upc_norm, media_type, "error" if state == "unavailable" else "not_found", mode=mode)
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "not_found", "isbn": upc_norm, "media_type": media_type,
             "message": i18n.gettext("Not found — add manually below"), "preview_cover": None,
             "enrich_status": state, "enrich_provider": scan_outcome.provider_label(product_result),
             "locations": items_common._manual_form_locations()},
        )

    # The thin-metadata notice, as a *state*, not as markup — the copy lives
    # in the template (G58). Projected from the enrichment record alone.
    #
    # **`product_result` is deliberately NOT folded in with `combine`.** On
    # this path it is always `found` by construction — `queries` comes from
    # `product["title"]` and the ladder is reached only when `queries` is
    # non-empty — so found-wins would return the product record and this would
    # answer `None`, filing every TMDb miss, rejection and 429 as a clean hit
    # with no notice at all. That is #44 and #42 reintroduced. The rule itself
    # is right and pinned: `test_provider_result.py`'s
    # `test_a_hit_beside_a_rejection_is_still_a_hit`. The product record's only
    # failure channel is the `if not queries:` early return above, which
    # projects from it instead.
    # `no_lookup` is assigned, never projected: `enrich_status` reads a
    # `ProviderResult` and a hardware scan has none — nothing was asked.
    enrich_status = "no_lookup" if is_hardware else scan_outcome.enrich_status(
        tmdb_result, has_provider=not no_metadata_provider
    )
    # `None` so no arm can interpolate a provider name that does not exist:
    # the template's `no_provider` arm names none, and this router cannot
    # reach an arm that does. A hardware scan names nobody, one step stronger.
    enrich_provider = None if (no_metadata_provider or is_hardware) else "TMDb"

    # Provenance, decided before the placeholder below overwrites `metadata`.
    # `tmdb` is a claim that TMDb answered — it must not be stamped on a row
    # filed from the UPC title because there was no key, the key was rejected,
    # or TMDb had nothing. The game branch has always done this (`source =
    # "igdb" if metadata else "upc"` below); the film branch hard-coded
    # `"tmdb"`, which the T5 notice turned into a card that argues with itself:
    # "DVD / Blu-ray via tmdb" directly above "Add a TMDb API key".
    source = "tmdb" if metadata else "upc"

    if metadata is None:
        # No provider hit, or no key: file the *cleaned* title rather than the
        # raw retail string. The item is still created when enrichment yields
        # nothing — that has always been the contract.
        metadata = {
            "title": queries[0], "description": None,
            "publish_year": None, "cover_url": None,
            "authors": None, "duration_mins": None,
        }

    return await file_film(
        request, templates, metadata=metadata, source=source, media_type=media_type,
        upc_norm=upc_norm, upc_key=upc_key, location_id=location_id, mode=mode,
        enrich_status=enrich_status, enrich_provider=enrich_provider,
        detect_reason=detect_reason, detect_overrode=detect_overrode, disc_format=disc_format,
    )


async def file_film(request: Request, templates, *, metadata: dict, source: str, media_type: str,
                    upc_norm: str, upc_key: str, location_id: int | None, mode: str,
                    enrich_status, enrich_provider, detect_reason="", detect_overrode=False,
                    disc_format: str | None = None):
    """The media-type guard, the insert, the cover and the filed card.

    `disc_format` is written by the insert alone: a duplicate, a promoted
    wishlist film and a restored one keep the value they have.

    A jigsaw puzzle is filed here too (`items_puzzle_scan`): its record alone
    carries a `publisher` and a `piece_count`.

    A scan that asks first (#340) gets the check card, and nothing is written.
    A pick on a choice card never asks: choosing was the check.
    """
    if media_type != "dvd":
        disc_format = None
    if scan_check.active(request):
        return scan_check.answer(
            request, templates, filer="film",
            args={"metadata": metadata, "source": source, "media_type": media_type,
                  "upc_norm": upc_norm, "upc_key": upc_key, "enrich_status": enrich_status,
                  "enrich_provider": enrich_provider, "detect_reason": detect_reason,
                  "detect_overrode": detect_overrode, "disc_format": disc_format},
            shown={"title": metadata["title"], "authors": metadata.get("authors"),
                   "publisher": metadata.get("publisher"),
                   "publish_year": metadata.get("publish_year"),
                   "cover_url": scan_check.cover_address(metadata.get("cover_url")),
                   "media_type": media_type, "code": upc_norm},
            find=lambda db: items_common._find_upc_row(db, upc_key, media_type),
            slot={"upc": upc_key, "media_type": media_type}, key={"upc": upc_key},
            provider=enrich_provider)
    # --- Duplicate check, part 2 of 2: media_type-keyed, under the write lock.
    #
    # `G18` — this is a guard-then-write route. The barcode-alone pre-check at
    # the top ran *before* the whole lookup window, so a rival scan of the same
    # barcode has had every one of those milliseconds to commit. BEGIN
    # IMMEDIATE takes the write lock before the guard query, so the check and
    # the insert see one consistent state, and the IntegrityError catch turns
    # a lost race into the duplicate card rather than a 500 — matching
    # `add_manual_item` (`items.py`, `TestIntegrityErrorGuard`).
    existing = None
    item_id = None
    value_error = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = items_common._find_upc_row(db, upc_key, media_type)
        if existing is None:
            try:
                item_id = insert_item(
                    db,
                    title=metadata["title"],
                    description=metadata.get("description"),
                    media_type=media_type,
                    publish_year=metadata.get("publish_year"),
                    authors=metadata.get("authors"),
                    publisher=metadata.get("publisher"),
                    piece_count=metadata.get("piece_count"),
                    duration_mins=metadata.get("duration_mins"),
                    location_id=location_id,
                    upc=upc_key,
                    disc_format=disc_format,
                    source=source,
                    # Was a follow-up UPDATE in a second transaction; owned is
                    # an item-creation field, so it belongs in the insert.
                    owned=0 if mode == "wishlist" else 1,
                    wishlisted=(mode == "wishlist"),
                )
            except ItemValueError as e:  # a stale location (#54)
                value_error = str(e)
            except sqlite3.IntegrityError:
                existing = items_common._find_upc_row(db, upc_key, media_type)
                if existing is None:
                    raise
        promoted = bool(existing) and mode != "wishlist" and item_write.promote_wishlisted(db, existing["id"], location_id=location_id)

    # _log_scan opens its own connection, so it must run outside the write
    # transaction above or it blocks on the lock that block still holds.
    if value_error:
        items_common._log_scan(upc_norm, media_type, "error", None, mode)
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": upc_norm, "message": value_error},
        )
    if existing:
        return items_common._duplicate_card(request, templates, upc_norm, media_type, existing, promoted, mode, upc=upc_key)

    # Download cover — skipped entirely on a restored row that already has
    # one, so the user's own cover survives the re-add (and no outbound call
    # is made for a cover we would then discard).
    cover_path = None
    if metadata.get("cover_url") and not restore_report.keeps_stored_cover(item_id):
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            cover_path = await covers._download_to_item(item_id, metadata["cover_url"], client)
        if cover_path:
            with get_db() as db:
                covers.set_item_cover(db, item_id, cover_path, touch=False)

    status = restore_report.restored_status(item_id, "wishlisted" if mode == "wishlist" else "added")
    items_common._log_scan(upc_norm, media_type, status, item_id, mode)

    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {
            "status": status, "isbn": upc_norm,
            **({"title": metadata["title"], "authors": metadata.get("authors"),
                "cover_path": cover_path}
               if status != "restored" else restore_report.restored_card(item_id, mode)),
            "item_id": item_id,
            "source": source, "media_type_label": i18n.gettext(MEDIA_TYPES.get(media_type, media_type)),
            "media_type": media_type,
            # Names what this filing recorded; a restored film kept its own.
            "disc_format_label": disc_formats.label(disc_format) if status != "restored" else "",
            # T5 renders these; T4 only has to carry them.
            "detect_reason": detect_reason, "detect_overrode": detect_overrode,
            "enrich_status": enrich_status, "enrich_provider": enrich_provider,
            "also_in": items_common._also_in(request, upc=upc_key),
        },
    )
    return resp


def normalise_kind(kind: str | None) -> str:
    """A card row's kind; anything unknown (an old cached page) files a film."""
    kind = (kind or "").strip()
    return kind if kind in ("tv", "season") else "movie"


def parse_season_number(raw: str | None) -> int | None:
    """A season row's number, or None when absent or not a non-negative integer."""
    return numbers.whole(raw or "", 0)


async def pick_film(request: Request, templates, *, tmdb_id: int, title: str, description: str,
                    publish_year: str, cover_url: str, upc: str, location_id: int | None,
                    mode: str, tags: str, reading_status: str,
                    kind: str = "movie", season_number: str = "", disc_format: str = ""):
    """File the film a choice card's Add button named, with the card's barcode.

    Shared by `POST /api/dvds/add` (a scan with a barcode) and Shelf Fill's
    own pick route, so each host's post-processing wraps the same filing
    (G103). The card posts the barcode as scanned; the key is normalised
    here. Answers no `HX-Trigger`: the card is the confirmation (G62).
    An unknown `disc_format` is dropped, not refused: the card carried it in a
    hidden field, so the person choosing a film never saw it.
    """
    try:
        recorded_format = disc_formats.parse(disc_format)
    except ValueError:
        recorded_format = None
    mode = "wishlist" if mode == "wishlist" else "add"
    upc_raw = (upc or "").strip() or None
    if upc_raw and upc_svc.detect_barcode_type(upc_raw) != "upc":
        upc_raw = None

    def error(message):
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": upc_raw or "", "message": message})

    year_raw = (publish_year or "").strip()
    metadata = {
        "title": (title or "").strip(), "description": description or None,
        "publish_year": numbers.whole(year_raw, 0),
        "cover_url": cover_url or None, "authors": None, "duration_mins": None,
    }
    kind = normalise_kind(kind)
    season = None
    if kind == "season":
        season = parse_season_number(season_number)
        if season is None:
            return error(i18n.gettext("Choose the season again"))
    with get_db() as db:
        tmdb_key = get_setting(db, "tmdb_api_key")
    if tmdb_id > 0 and tmdb_key:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            if kind == "movie":
                metadata = await _film_metadata(
                    {"tmdb_id": tmdb_id, **metadata}, tmdb_key, client)
            else:
                metadata = await title_lookup.tv_metadata(
                    kind, tmdb_id, season, metadata, client, api_key=tmdb_key)
    if not (metadata["title"] or "").strip():
        return error(i18n.gettext("Title is required"))
    try:
        with tags_svc.default_tags(tags), item_write.default_reading_status(reading_status):
            return await file_film(
                request, templates, metadata=metadata,
                source="tmdb" if tmdb_id > 0 else "upc", media_type="dvd",
                upc_norm=upc_raw or "", upc_key=upc_svc.normalize_upc(upc_raw or ""),
                location_id=location_id, mode=mode, enrich_status=None, enrich_provider=None,
                disc_format=recorded_format)
    except item_write.InvalidReadingStatus as e:
        return error(str(e))


async def _film_metadata(pick: dict, tmdb_key: str, client: httpx.AsyncClient) -> dict:
    """The fields to file for a picked film: the search hit, overlaid with details.

    `tmdb.movie_details` adds the director(s) and the runtime. A details
    failure keeps the hit's own fields and never stops the filing, and it
    adds no notice: the film itself was found (design § 3).
    """
    metadata = {
        "title": pick.get("title"), "description": pick.get("description"),
        "publish_year": pick.get("publish_year"), "cover_url": pick.get("cover_url"),
        "authors": None, "duration_mins": None,
    }
    details = await tmdb.movie_details(pick.get("tmdb_id"), tmdb_key, client)
    if details.found and isinstance(details.payload, dict):
        d = details.payload
        for key in ("title", "description", "publish_year", "cover_url"):
            if d.get(key):
                metadata[key] = d[key]
        metadata["authors"] = d.get("directors")
        metadata["duration_mins"] = d.get("duration_mins")
    return metadata


def _merge_rows(first: list[dict], second: list[dict]) -> list[dict]:
    """Pure. `first`, then `second`, each `(kind, tmdb_id, season_number)` once (R3).

    A film row carries no `kind` and counts as `movie`. A row with no
    `tmdb_id` is always kept: two id-less rows are never the same title.
    """
    seen = set()
    merged = []
    for row in [*first, *second]:
        if row.get("tmdb_id") is not None:
            key = (normalise_kind(row.get("kind")), row.get("tmdb_id"), row.get("season_number"))
            if key in seen:
                continue
            seen.add(key)
        merged.append(row)
    return merged


def _choice_card(request: Request, templates, *, upc_norm: str, choices: list[dict],
                 fallback_title: str, location_id: int | None, mode: str,
                 pick_action: str = "/api/dvds/add", fill_session_id: int | None = None,
                 fill_entry: int | str = "", fill_snapshot: dict | None = None,
                 disc_format: str | None = None):
    """The films a doubtful scan could be: one Add button each, carrying the barcode.

    Not logged: nothing was filed yet, and the pick logs itself. The last
    button files `fallback_title` (the ladder's `queries[0]`) with no TMDb
    id. `pick_action` is where the rows post, so Shelf Fill can send the pick
    back through its own route (decision 11). The context is the card's whole
    state, so Shelf Fill can re-render from it. `disc_format` is what the retail
    title said: the pick has only the cleaned title. The `fill_*` keywords are
    Shelf Fill's session (T9): Decide later, and the entry a pick resolves.
    """
    return templates.TemplateResponse(
        request, "fragments/dvd_search_results.html",
        {"from_scan": True, "status": "film_choice", "upc": upc_norm, "results": choices,
         "fallback_title": fallback_title, "location_id": location_id or "", "mode": mode,
         "pick_action": pick_action, "fill_session_id": fill_session_id,
         "fill_entry": fill_entry, "fill_snapshot": fill_snapshot,
         "disc_format": disc_format},
    )
