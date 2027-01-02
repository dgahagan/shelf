import asyncio
import json
import logging
import os
import sqlite3
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request, Form, Query
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.responses import StreamingResponse

from app import browse_filters
from app import background, household, i18n, next_page, numbers, row_ids
from app.i18n import NC_
from app.features import feature_enabled
from app.auth import require_role, require_server_admin

logger = logging.getLogger(__name__)
from app.config import MEDIA_TYPES, BOOK_MEDIA_TYPES, HTTP_TIMEOUT, DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, MAX_PAGE, BULK_VISIBILITY_MAX, canonical_media_type, status_labels
from app.database import get_db, get_setting, gc_orphaned_series_meta
from app.json_body import json_object
from app.services import finish_together, isbn_holder, membership, reading
from app.routers.series import MAX_SERIES_NAME
from app.routers import item_edit_answer, items_book_scan, items_browse, items_common
from app.routers.item_edit_answer import Refusal
from app.routers import items_scan_modes, scan_check, scan_copy_left, scan_inventory
from app.routers import periodicals as periodicals_router
from app.services import isbn as isbn_svc
from app.services import rating, series_defaults, series_names, series_number
from app.services import browse_counts
from app.services import browse_query
from app.services import cross_library, custom_links
from app.services import card_credits
from app.services.item_write import (IdentifierInTrash, ItemValueError,
                                     insert_item, update_item_fields,
                                     update_items_fields, validate_item_fields,
                                     validated_location_id)
from app.services import item_write  # _coerce_owned (bulk update), promote_wishlisted (scan), trash_item (delete)
from app.services import hardcover, covers
from app.services import detect, edit_form
from app.services import cover_queue as cover_queue  # the tests patch its queue here; items_book_scan enqueues
from app.services import legacy_book
from app.services import periodicals as periodicals_svc
from app.services import scan_outcome
from app.services import borrowings, fill_sessions, item_contents, item_merge
from app.services import restore_report
from app.services import tags as tags_svc
from app.services import item_template
from app.services import upc as upc_svc, igdb
from app.services import synopsis as synopsis_svc

router = APIRouter(prefix="/api")













def _find_duplicate_item(db, isbn13: str | None, upc_code: str | None, media_type: str) -> dict | None:
    """Existing item carrying this barcode for this media type, if any.

    Mirrors the two constraints an items insert can trip — UNIQUE(isbn,
    media_type) and the partial unique index on (upc, media_type) — so a
    caller can report a duplicate instead of letting IntegrityError escape.
    """
    if isbn13:
        row = isbn_holder.live_item(db, isbn13, media_type)
        if row:
            return dict(row)
    if upc_code:
        row = db.execute(
            "SELECT id, title FROM items_live WHERE upc = ? AND media_type = ?",
            (upc_code, media_type),
        ).fetchone()
        if row:
            return dict(row)
        # Rows written before #20 kept the barcode in items.isbn, zero-padded
        # by to_isbn13() — the same canonical form normalize_upc() produces,
        # so this matches them exactly. Migration 21 re-files them, but it
        # skips any row whose move would collide, and an older instance may
        # still share the database. No real ISBN can land here: ISBN-13 is
        # always 978/979, which detect_barcode_type() classifies as an ISBN.
        row = db.execute(
            "SELECT id, title FROM items_live WHERE isbn = ? AND media_type = ?",
            (upc_code, media_type),
        ).fetchone()
        if row:
            return dict(row)
    return None


async def _verify_legacy_book_barcode(raw: str) -> legacy_book.LegacyBookResolution:
    """Resolve every supported legacy scan through the normal book cascade."""

    with get_db() as db:
        hc_token = get_setting(db, "hardcover_token") or None
        google_api_key = get_setting(db, "google_books_api_key") or None

    candidates = legacy_book.isbn13_candidates(raw)
    logger.info(
        "Resolving legacy UPC+5 %s through ISBN candidates %s",
        raw,
        ", ".join(candidates),
    )
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        async def lookup_candidate(candidate: str):
            return await items_common._lookup_metadata(
                candidate,
                hc_token,
                client,
                google_api_key=google_api_key,
            )

        return await legacy_book.resolve(raw, lookup_candidate)


def _get_confirmed_legacy_mapping(raw: str) -> str | None:
    """Use a learned ISBN only when it is valid for this exact barcode."""

    key = legacy_book.mapping_key(raw)
    candidates = legacy_book.isbn13_candidates(raw)
    if key is None or not candidates:
        return None

    with get_db() as db:
        row = db.execute(
            "SELECT isbn13 FROM legacy_book_mappings WHERE barcode = ?", (key,)
        ).fetchone()
    if not row:
        return None

    isbn13 = row["isbn13"]
    pair = isbn_svc.canonical_isbn_pair(isbn13)
    if pair is None or pair[0] != isbn13 or isbn13 not in candidates:
        # A mapping is identity evidence only for the candidate set that
        # produced it. Corruption, an old weak constraint, or a future parser
        # change must fall back to fresh verification rather than widening
        # that trust.
        logger.error(
            "Ignoring invalid legacy barcode mapping %s -> %s; candidates=%s",
            key,
            isbn13,
            ", ".join(candidates),
        )
        return None
    return isbn13


def _save_confirmed_legacy_mapping(raw: str, isbn13: str) -> None:
    """Persist one explicitly selected, positively verified ISBN candidate.

    Within a Shelf Fill claim it is only staged, and saved with the filing.
    """

    key = legacy_book.mapping_key(raw)
    candidates = legacy_book.isbn13_candidates(raw)
    pair = isbn_svc.canonical_isbn_pair(isbn13)
    if key is None or pair is None or pair[0] != isbn13 or isbn13 not in candidates:
        raise ValueError("Legacy barcode confirmation is not a valid candidate")

    if not fill_sessions.stage_legacy_mapping(key, isbn13):
        with get_db() as db:
            fill_sessions.save_legacy_mapping(db, key, isbn13)


def _legacy_choice_context(
    resolution: legacy_book.LegacyBookResolution,
) -> list[dict[str, str | None]]:
    """Return presentation-safe choices from verified matches only."""

    choices = []
    for match in resolution.matches:
        authors = match.metadata.get("authors")
        choices.append(
            {
                "isbn13": match.isbn13,
                "isbn10": isbn_svc.isbn13_to_isbn10(match.isbn13),
                "title": str(match.metadata.get("title") or match.isbn13),
                "authors": str(authors) if authors else None,
            }
        )
    return choices


def _legacy_resolution_message(resolution: legacy_book.LegacyBookResolution) -> str:
    if resolution.outcome == "ambiguous":
        return i18n.gettext("Older book barcode matches more than one book — scan the printed ISBN")
    if resolution.outcome == "unproved":
        return i18n.gettext("Is this the book in your hand?")
    if resolution.outcome == "inconclusive":
        return i18n.gettext(
            "Couldn’t safely verify this older book barcode right now — "
            "try again later or scan the printed ISBN"
        )
    return i18n.gettext(
        "Older book barcode recognized, but no unique book match was found — "
        "scan the printed ISBN instead"
    )


# Modes that operate on existing items (not add/wishlist)
_EXISTING_ITEM_MODES = {"lend", "return", "move", "inventory", "lookup", "quick_rate"}


@router.post("/scan")
async def scan_isbn(
    request: Request, isbn: str = Form(...), media_type: str = Form("book"),
    location_id: row_ids.StoredInt | None = Form(None), platform: str = Form(""),
    mode: str = Form("add"), borrower_id: row_ids.StoredInt | None = Form(None),
    legacy_confirm_isbn13: str = Form(""),
    legacy_supplement: str = Form(""),
    tags: str = Form(""), reading_status: str = Form(""),
    audit_id: str = Form(""),
    # Annotated, so that a direct call that leaves it out (Shelf Fill, the API)
    # gets "" and not FastAPI's Form object, which counts as true.
    check: Annotated[str, Form()] = "",
    _=Depends(require_role("editor")),
):
    """Thin wrapper: whatever `_scan_isbn_inner` files takes the default tags and reading status in its own transaction (G118)."""
    # Raw text, parsed only in Inventory mode: every mode submits the Scan
    # page's persisted value, and an int field would 422 on a corrupt one
    # before the handler could ignore it.
    audit_id = numbers.whole(audit_id, 1) if mode == "inventory" else None
    scan_check.start(request, check=check, code=isbn, mode=mode, location_id=location_id, tags=tags,
                     reading_status=reading_status, media_type=media_type)
    try:
        with tags_svc.default_tags(tags), item_write.default_reading_status(reading_status):
            return await _scan_isbn_inner(request, isbn, media_type, location_id, platform, mode,
                                          borrower_id, legacy_confirm_isbn13, legacy_supplement, tags, reading_status, audit_id)
    except item_write.InvalidReadingStatus as e:
        return request.app.state.templates.TemplateResponse(
            request, "fragments/scan_result.html", {"status": "error", "isbn": isbn, "message": str(e)})


async def _scan_isbn_inner(request, isbn, media_type, location_id, platform, mode, borrower_id,
                            legacy_confirm_isbn13, legacy_supplement, tags, reading_status, audit_id=None):
    """Scan a barcode: mode-aware dispatch for add, lend, return, move, inventory, lookup, quick_rate."""
    templates = request.app.state.templates
    raw = isbn.strip()
    media_type = canonical_media_type(media_type)  # above every mode's guards

    # #90: a bare legacy UPC carries no title, so the card below asks for the
    # five digits printed beside it.  Typing them turns the scan into the
    # 17-digit form #88 already resolves, so this rewrite happens *above* mode
    # dispatch — `_get_confirmed_legacy_mapping` does too, and a completed
    # value has to reach it.  Nothing else in this route reads the supplement.
    # A picked DVD, CD or game keeps the ordinary path (#340). The type picker
    # is hidden in the modes for existing items, so there it says nothing.
    legacy_applies = mode in _EXISTING_ITEM_MODES or legacy_book.applies_to_pick(raw, media_type)
    completed = legacy_book.complete(raw, legacy_supplement) if legacy_applies else None
    if completed:
        raw = completed

    # A legacy price-point barcode is an identity problem, not an ordinary UPC
    # lookup. Resolve it before any mode can act on an existing item, so an
    # ambiguous or incompletely verified scan cannot mutate a guessed row.
    legacy_candidates = legacy_book.isbn13_candidates(raw) if legacy_applies else ()
    legacy_isbn13 = None
    legacy_metadata = None
    legacy_source = "manual"
    legacy_hc_ids = {}
    legacy_cascade = None

    if legacy_candidates:
        legacy_isbn13 = _get_confirmed_legacy_mapping(raw)
        if legacy_isbn13:
            logger.info(
                "Using confirmed legacy UPC+5 mapping %s -> %s",
                legacy_book.mapping_key(raw),
                legacy_isbn13,
            )
        else:
            resolution = await _verify_legacy_book_barcode(raw)
            confirmed = isbn_svc.normalize_isbn(legacy_confirm_isbn13)
            selected = None
            if confirmed and isbn_svc.validate_isbn13(confirmed):
                selected = next(
                    (match for match in resolution.matches if match.isbn13 == confirmed),
                    None,
                )
            confirmation_accepted = (
                bool(legacy_confirm_isbn13)
                and resolution.outcome in {"found", "unproved", "ambiguous"}
                and selected is not None
            )

            if resolution.outcome in {"unproved", "ambiguous"} and not confirmation_accepted:
                if legacy_confirm_isbn13:
                    logger.warning(
                        "Rejected unverified legacy UPC+5 confirmation %s -> %s",
                        raw,
                        legacy_confirm_isbn13,
                    )
                # The operation is paused for a deliberate identity choice;
                # log and mutate only after that choice completes the mode.
                return templates.TemplateResponse(
                    request,
                    "fragments/scan_result.html",
                    {
                        "status": "legacy_ambiguous",
                        "isbn": raw,
                        "message": _legacy_resolution_message(resolution),
                        "legacy_candidates": _legacy_choice_context(resolution),
                        "legacy_unproved": resolution.outcome == "unproved",
                        "media_type": media_type,
                        "location_id": location_id,
                        "platform": platform,
                        "mode": mode,
                        "borrower_id": borrower_id,
                        "tags": tags,
                        "reading_status": reading_status,
                        "audit_id": audit_id if mode == "inventory" else None,
                    },
                )

            if legacy_confirm_isbn13 and not confirmation_accepted:
                logger.warning(
                    "Rejected stale or unverifiable legacy UPC+5 confirmation %s -> %s",
                    raw,
                    legacy_confirm_isbn13,
                )
                items_common._log_scan(raw, "book", "error", mode=mode)
                return templates.TemplateResponse(
                    request,
                    "fragments/scan_result.html",
                    {
                        "status": "error",
                        "isbn": raw,
                        "message": i18n.gettext(
                            "Couldn’t safely verify the selected book right now — "
                            "scan the printed ISBN or try again"
                        ),
                    },
                )

            if confirmation_accepted:
                assert selected is not None
                _save_confirmed_legacy_mapping(raw, selected.isbn13)
                legacy_isbn13 = selected.isbn13
                legacy_metadata = selected.metadata
                legacy_source = selected.source
                legacy_hc_ids = selected.hc_ids
                legacy_cascade = selected.cascade
                logger.info(
                    "Confirmed legacy UPC+5 mapping %s -> %s",
                    legacy_book.mapping_key(raw),
                    legacy_isbn13,
                )
            elif resolution.outcome == "found":
                legacy_isbn13 = resolution.isbn13
                legacy_metadata = resolution.metadata
                legacy_source = resolution.source
                legacy_hc_ids = resolution.hc_ids or {}
                legacy_cascade = resolution.cascade
            else:
                items_common._log_scan(raw, "book", "error", mode=mode)
                return templates.TemplateResponse(
                    request,
                    "fragments/scan_result.html",
                    {
                        "status": "error",
                        "isbn": raw,
                        "message": _legacy_resolution_message(resolution),
                    },
                )

    # --- Modes that operate on existing items ---
    if mode in _EXISTING_ITEM_MODES:
        lookup_barcode = legacy_isbn13 if legacy_candidates else raw
        item = items_scan_modes._find_item_by_barcode(lookup_barcode)
        if item and item.get("deleted_at"):  # in Trash: report, never act
            return items_scan_modes._scan_mode_in_trash(
                request, templates, item, raw, mode, location_id=location_id,
                audit_id=audit_id if mode == "inventory" else None)
        if item and item.get("copy_left_on"):  # a copy that left: say so, never act
            return scan_copy_left.report(
                request, templates, item, raw, mode, location_id=location_id,
                audit_id=audit_id if mode == "inventory" else None)
        # inventory mode handles not-found specially
        if mode == "inventory":
            return scan_inventory._scan_mode_inventory(
                request,
                templates,
                item,
                location_id,
                raw,
                audit_id=audit_id,
            )
        if not item:
            items_common._log_scan(raw, "", "not_owned", None, mode)
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {"status": "not_owned", "isbn": raw, "message": i18n.gettext("Not in your collection"),
                 "also_in": items_common._also_in(request, barcode=lookup_barcode)},
            )
        if mode == "lend":
            return items_scan_modes._scan_mode_lend(request, templates, item, borrower_id, raw)
        if mode == "return":
            return items_scan_modes._scan_mode_return(request, templates, item, raw)
        if mode == "move":
            return items_scan_modes._scan_mode_move(request, templates, item, location_id, raw)
        if mode == "lookup":
            return items_scan_modes._scan_mode_lookup(request, templates, item, raw)
        if mode == "quick_rate":
            return items_scan_modes._scan_mode_quick_rate(request, templates, item, raw)

    # --- Add / Wishlist modes (create new items) ---
    if (labelled := items_scan_modes._copy_label_duplicate(request, templates, raw, mode)):
        return labelled
    if legacy_candidates:
        # The legacy resolver already produced a canonical ISBN and metadata
        # when it had to ask providers.  A learned mapping still needs the
        # ordinary lookup below so its current title/edition data is used.
        barcode_type = "isbn"
        assert legacy_isbn13 is not None
        isbn13 = legacy_isbn13
    else:
        # A 977 is GS1's ISSN prefix: the barcode decides, whatever the hint (G57).
        if periodicals_svc.parse_barcode(raw):
            return await periodicals_router.render_scan_candidate(request, templates, raw, location_id, mode)
        # #90: a *known* legacy publisher prefix scanned without its supplement
        # is a book whose title nobody knows yet — never an ordinary product.
        # Stop here and ask for the five digits rather than spend a UPC lookup
        # that would file a confident wrong answer (a DVD).  This sits below
        # mode dispatch on purpose: rows already misfiled under the bare UPC
        # must stay findable by lend/return/move/inventory/lookup/quick_rate.
        bare_upc = legacy_book.incomplete(raw) if legacy_applies else None
        if bare_upc:
            return templates.TemplateResponse(
                request,
                "fragments/scan_result.html",
                {
                    "status": "legacy_incomplete",
                    "isbn": bare_upc,
                    # Anything the user actually submitted and that `complete`
                    # refused gets an explanation; only an untouched field
                    # (the first render after the scan) is silent.
                    "supplement_rejected": bool(legacy_supplement),
                    "media_type": media_type,
                    "location_id": location_id,
                    "platform": platform,
                    "mode": mode,
                    "borrower_id": borrower_id,
                    "tags": tags,
                    "reading_status": reading_status,
                    "check": scan_check.active(request) is not None,
                },
            )

        # Detect barcode type — route ordinary UPC barcodes to DVD/product
        # lookup. Legacy UPC+5 values never reach this branch, and a bare
        # legacy UPC is stopped just above it.
        barcode_type = upc_svc.detect_barcode_type(raw)
        if barcode_type == "upc":
            return await items_common._scan_upc(
                request,
                templates,
                raw,
                media_type,
                location_id,
                platform or None,
                mode=mode,
            )

        # Check the digit of the ISBN as scanned — before any provider call, so
        # a mistyped ISBN never costs a lookup (#54). Not of its ISBN-13 form:
        # `to_isbn13` gives a converted ISBN-10 a fresh digit, so that passes.
        pair = isbn_svc.canonical_isbn_pair(raw)
        if pair is None:
            items_common._log_scan(isbn, media_type, "error", mode=mode)
            return templates.TemplateResponse(
                request,
                "fragments/scan_result.html",
                # This branch is also what a *title* typed into the scan box
                # reaches, which is the whole reason it offers the manual
                # panel (#120). The offer is gated on this flag and NOT on
                # `status == 'error'`: manual_add's own four validation
                # errors render the same arm, and a link back into the form
                # they came from is a loop. Exactly one branch sets it.
                {"status": "error", "isbn": isbn, "message": i18n.gettext("Invalid ISBN"),
                 "offer_manual": True, "manual_add_text": raw},
            )
        isbn13 = pair[0]
        barcode_type = "isbn"  # a valid ISBN-10 ending in X is detected as "unknown"

    # §1 — the barcode outranks the dropdown when it is certain. A 978/979
    # prefix is certain, so a stale "DVD" or "Video Game" in the picker is
    # overridden to Book here rather than filing a novel as a disc; the
    # book-family distinctions the barcode genuinely cannot make
    # (audiobook / ebook / comic) are left to the user.
    #
    # There is no product record on this branch — an ISBN never reaches UPC
    # Item DB — so tiers 2 and 3 have nothing to read and tier 1 decides
    # alone. Everything below this line uses the *resolved* type: the
    # duplicate check keys on it, and so does the row that gets saved.
    hint = media_type
    detection = detect.detect_media_type(barcode_type, hint, None, None)
    media_type = detection.media_type
    detect_reason = detection.reason
    detect_overrode = media_type != hint

    # Check duplicate. An Add-mode scan of a wishlisted book is the purchase:
    # it becomes owned (#125). The read and that write share one write lock,
    # taken first (G18); the scan is logged after the block (G3).
    promoted = False
    asks = scan_check.active(request) is not None  # then a wish is not bought yet
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = isbn_holder.live_item(db, isbn13, media_type)
        if existing and mode != "wishlist" and not asks:
            promoted = item_write.promote_wishlisted(db, existing["id"], location_id=location_id)
    if existing and asks:
        return scan_check.held(request, templates, code=isbn13, log_type=media_type, holder=existing,
                               key={"isbn": isbn13, "media_type": media_type})
    if existing:
        return items_common._duplicate_card(request, templates, isbn13, media_type, existing, promoted, mode, isbn=isbn13, media_type=media_type)

    # Get optional metadata-provider credentials — and refuse a stale location
    # id here rather than after the cascade: the funnel would raise on the
    # save, but not before the lookup had been paid for.
    location_error = None
    with get_db() as db:
        try:
            location_id = validated_location_id(db, location_id)
        except ItemValueError as e:
            location_error = str(e)
        hc_token = get_setting(db, "hardcover_token") or None
        google_api_key = get_setting(db, "google_books_api_key") or None
    if location_error:
        items_common._log_scan(isbn13, media_type, "error", mode=mode)
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": isbn13, "message": location_error},
        )

    logger.info("Scanning ISBN %s (type=%s, mode=%s)", isbn13, media_type, mode)
    # No try/except around this block any more: every leg returns
    # `transport_failed` rather than raising, and `_fetch_preview_cover`
    # swallows everything of its own, so the old `httpx.TimeoutException` /
    # `NetworkError` arms had become dead code that reads as live (G47). The
    # connectivity card is rendered from the cascade outcome below; the
    # separate "timed out — try again" wording collapses into it.
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        if legacy_metadata is not None:
            # Reuse the exact positively verified result that resolved an
            # ambiguous/unique legacy scan. This avoids a second provider
            # lookup whose answer could differ from the identity decision.
            metadata = legacy_metadata
            source = legacy_source
            hc_ids = legacy_hc_ids
            cascade = legacy_cascade
        else:
            metadata, source, hc_ids, cascade = await items_common._lookup_metadata(
                isbn13, hc_token, client, google_api_key=google_api_key
            )

        if not metadata:
            in_trash = items_book_scan.unnamed_in_trash(request, templates, isbn13, media_type, mode)
            if in_trash is not None:
                return in_trash
            # G47 applied to the book path: a cascade that could not reach
            # anybody is not a book that does not exist. Only an Open
            # Library exception used to reach this card; the other three
            # legs swallowed their transport failures into `not_found`.
            # A provider 5xx is neither: it is not a missing record (logged
            # `error`) and not a network failure (no connectivity card — the
            # manual form still belongs here). `scan_outcome` decides which,
            # as `offline` vs `unavailable` (issue #190).
            state = scan_outcome.not_found_status(cascade)
            if state == "offline":
                logger.warning("Network error looking up ISBN %s", isbn13)
                items_common._log_scan(isbn13, media_type, "error", mode=mode)
                return templates.TemplateResponse(
                    request, "fragments/scan_result.html",
                    {"status": "error", "isbn": isbn13,
                     "message": i18n.gettext("Network error during lookup — check connectivity")},
                )

            preview_cover = await items_common._fetch_preview_cover(isbn13, client)
            items_common._log_scan(isbn13, media_type,
                                   "error" if state == "unavailable" else "not_found", mode=mode)
            # The same vocabulary the added-card notice uses, projected
            # from the cascade record — so `rejected` reaches the arm
            # `fragments/scan_result.html` has always carried for it and
            # the card can name the credential that was refused.
            # `not_found_status`, not `enrich_status`: this card's own
            # message already says "Not found", so a `no_match` notice
            # would repeat it. Both UPC branches project the same way.
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {
                    "status": "not_found", "isbn": isbn13, "media_type": media_type,
                    "message": i18n.gettext("Not found — add manually below"),
                    "preview_cover": preview_cover,
                    "enrich_status": state,
                    "enrich_provider": scan_outcome.provider_label(cascade),
                    "locations": items_common._manual_form_locations(),
                },
            )

    return await items_book_scan.file_book(
        request, templates, metadata=metadata, source=source, hc_ids=hc_ids, isbn13=isbn13,
        media_type=media_type, location_id=location_id, mode=mode,
        detect_reason=detect_reason, detect_overrode=detect_overrode)


#: The tag "Save anyway" files an unidentified scan under (library language).
UNRESOLVED_TAG = NC_("tag", "Unresolved")


@router.post("/items/manual")
async def manual_add(request: Request, _=Depends(require_role("editor"))):
    """Manually add an item with optional cover upload. Returns HTMX fragment."""
    templates = request.app.state.templates
    form = await request.form()

    title = form.get("title", "").strip()
    # "Save anyway" on a not_found card: file the bare code now, tagged so it
    # can be found and completed later, rather than lose the scan.
    unresolved = form.get("unresolved") == "1"
    tags_raw = form.get("tags") or ""
    if unresolved:
        title = title or form.get("isbn", "").strip()
        tags_raw = ";".join(t for t in (tags_raw, i18n.library_pgettext("tag", UNRESOLVED_TAG)) if t)
    if not title:
        return items_common._refused_add(request, form.get("isbn", ""), i18n.gettext("Title is required"))

    isbn = form.get("isbn", "").strip()
    media_type = canonical_media_type(form.get("media_type", "book"))
    # Defaulted to "add" to match /api/scan's own Form("add") at :233 — the
    # value reaches scan_log.mode, so an absent field must log what the scan
    # route would log for the same submission.
    mode = form.get("mode", "add")

    # A UPC belongs in items.upc, never in items.isbn (#20). to_isbn13()
    # will happily zero-pad a 12-digit UPC-A into something ISBN-shaped, so
    # every manually-added disc and game used to be filed in the wrong
    # column: the UPC scan path (which reads items.upc) could never find it
    # again, and scanning the same barcode a second time offered the manual
    # form again and then tripped UNIQUE(isbn, media_type) with a 500.
    barcode_type = upc_svc.detect_barcode_type(isbn) if isbn else "unknown"
    if barcode_type == "upc":
        upc_code = upc_svc.normalize_upc(isbn)
        isbn13 = None
    else:
        upc_code = None
        # The check digit, before anything else runs (#54). The funnel would
        # refuse it too; refusing here keeps the card's wording and keys the
        # duplicate check on a real ISBN. The funnel derives isbn10.
        pair = isbn_svc.canonical_isbn_pair(isbn) if isbn else None
        if isbn and pair is None:
            return items_common._refused_add(request, isbn, i18n.gettext("Invalid ISBN"))
        isbn13 = pair[0] if pair else None

    pub_year_raw = (form.get("publish_year") or "").strip()
    if pub_year_raw:
        pub_year = numbers.whole(pub_year_raw)
        if pub_year is None:
            return items_common._refused_add(request, isbn, i18n.gettext("Invalid publish year"))
    else:
        pub_year = None

    platform = (form.get("platform") or "").strip() or None
    # The funnel judges it (`InvalidPieceCount`), as it does the platform.
    piece_count = (form.get("piece_count") or "").strip() or None
    language = form.get("language", "").strip() or None

    # #19 "copy from" prefill: series_name + location_id are optional and
    # only reach here if the picker filled them in (or the user typed them).
    series_name = form.get("series_name", "").strip() or None
    if series_name and len(series_name) > MAX_SERIES_NAME:
        series_name = series_name[:MAX_SERIES_NAME]
    location_id_raw = (form.get("location_id") or "").strip()
    location_id = numbers.whole(location_id_raw) if location_id_raw else None
    if location_id_raw and location_id is None:
        return items_common._refused_add(request, isbn, i18n.gettext("Location not found"))

    # Media type, platform and location are the funnel's to check (#54):
    # `insert_item` raises `ItemValueError` and the card carries its message.
    # Rendered after the block so nothing runs under the write.
    value_error = None
    promoted = False
    fill_entry = form.get("fill_entry", "")
    try:
        with get_db() as db:
            # The duplicate guard and the insert (or the promotion below) share
            # one write lock, taken before the guard reads (G18).
            db.execute("BEGIN IMMEDIATE")
            # A Shelf Fill session refuses before the guard reads (codex R4).
            fill_sessions.record_for_request(db, request, barcode=isbn, fill_entry=fill_entry)
            existing = _find_duplicate_item(db, isbn13, upc_code, media_type)
            if existing is None:
                # Wishlist intent rides the insert, not a second transaction: a
                # restoring funnel has to be told it, and the demote this
                # replaced also sat outside the lock above.
                wishlist = {"owned": 0, "wishlisted": True} if mode == "wishlist" else {}
                try:
                    with tags_svc.default_tags(tags_raw), \
                            item_write.default_reading_status(form.get("reading_status") or ""):
                        item_id = insert_item(
                            db,
                            **wishlist,
                            title=title,
                            authors=form.get("authors"),
                            isbn=isbn13,
                            upc=upc_code,
                            media_type=media_type,
                            publisher=form.get("publisher"),
                            publish_year=pub_year,
                            platform=platform,
                            piece_count=piece_count,
                            series_name=series_name,
                            location_id=location_id,
                            language=language,
                            source="manual",
                        )
                except ItemValueError as e:
                    value_error = str(e)
                except sqlite3.IntegrityError:
                    # Lost a race with a concurrent add, or the barcode is on a row
                    # filed before the #20 re-file migration. Either way the user
                    # gets the duplicate card rather than a 500.
                    existing = _find_duplicate_item(db, isbn13, upc_code, media_type)
                    if existing is None:
                        raise
            # Adding a wishlisted item in Add mode is buying it (#125).
            if existing and mode != "wishlist":
                promoted = item_write.promote_wishlisted(db, existing["id"], location_id=location_id)
            if mode != "wishlist" and not value_error and (existing is None or promoted):
                fill_sessions.record_for_request(
                    db, request, barcode=isbn, item_id=existing["id"] if existing else item_id,
                    location_id=location_id, fill_entry=fill_entry, defaults=form)
    except fill_sessions.REFUSALS:
        from app.routers import shelf_fill  # deferred: shelf_fill imports this module
        fill = shelf_fill._fill_context(request)
        return (shelf_fill._preflight(
                    request, fill, isbn, shelf_fill._fill_entry_id(fill, fill_entry), toast=True)
                or shelf_fill._render_refusal(request, fill, isbn, closed=True, toast=True))

    if value_error:
        return items_common._refused_add(request, isbn, value_error)

    if existing:
        return items_common.with_fill_oob(request, items_common._duplicate_card(
            request, templates, isbn13 or upc_code or "", media_type, existing, promoted, mode))


    status = restore_report.restored_status(
        item_id, "wishlisted" if mode == "wishlist" else "added")

    # Handle cover upload.
    #
    # Everything from here to the UPDATE is enrichment over a row that is
    # already committed — twice, in wishlist mode. A filesystem or network
    # failure used to escape as a 500 over an add that had in fact
    # succeeded, and the user's natural retry filed a *second* row: a
    # title-only manual add carries no identifier, so `_find_duplicate_item`
    # cannot recognise the one already stored and nothing else can either.
    # The item is the thing the user asked for; the cover is not worth
    # losing it over, and rolling the row back instead would only trade
    # this failure for an orphaned file.
    cover_path = None
    cover_failed = False
    try:
        cover_file = form.get("cover")
        if cover_file and hasattr(cover_file, "read"):
            content = await cover_file.read(covers.MAX_COVER_SIZE + 1)
            if content and len(content) > 100:
                cover_path = covers.save_uploaded_cover(item_id, content)

        # If no upload, check for preview cover from scan, then try Amazon —
        # unless this restored a row that keeps its stored cover.
        if not cover_path and isbn13 and not restore_report.keeps_stored_cover(item_id):
            cover_path = covers.promote_preview(isbn13, item_id)
            # The remote fallback honours SHELF_DISABLE_COVER_ENRICH, as CSV
            # import and intake do: with it set (the E2E server) a manual add
            # makes no third-party call. An upload or scan preview still lands.
            if not cover_path and not os.environ.get("SHELF_DISABLE_COVER_ENRICH"):
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                    cover_path = await covers.download_cover(item_id, isbn13, None, None, client)

        if cover_path:
            with get_db() as db:
                covers.set_item_cover(db, item_id, cover_path, touch=False)
    except Exception:
        logger.warning(
            "manual add %s: cover could not be saved", item_id, exc_info=True
        )
        cover_path = None
        cover_failed = True

    items_common._log_scan(isbn13 or upc_code or "", media_type, status, item_id, mode)

    # A restored row shows its stored title and authors, in the toast too (G291);
    # an explicitly uploaded cover still wins over the stored one.
    card = {"title": title, "authors": form.get("authors")}
    if status == "restored":  # empty when it went back to Trash meanwhile
        card = restore_report.restored_card(item_id, mode) or card
    if cover_path:
        card["cover_path"] = cover_path

    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {
            "status": status,
            "isbn": isbn13 or upc_code or "",
            **card,
            "item_id": item_id,
            "source": "manual",
            "media_type_label": i18n.gettext(MEDIA_TYPES.get(media_type, media_type)), "media_type": media_type,
        },
    )
    # Say what actually happened. Silently dropping the cover would leave the
    # user with a coverless item and no idea why; the item page can retry it.
    resp.headers["HX-Trigger"] = items_common._added_toast(card["title"], "added", mode, cover_failed=cover_failed)
    return items_common.with_fill_oob(request, resp)


@router.get("/items/suggest")
async def suggest_items(q: str = "", _=Depends(require_role("editor"))):
    """Title-prefix suggestions for the manual-add "copy from" picker (#19).

    JSON only (no HTMX fragment) — the picker is a small Alpine dropdown, not
    a server-rendered list.
    """
    q = q.strip()[:200]
    if not q:
        return JSONResponse([])
    with get_db() as db:
        rows = db.execute(
            "SELECT id, title, authors FROM items_live WHERE title LIKE ? "
            "ORDER BY title COLLATE NOCASE LIMIT 10",
            (f"{q}%",),
        ).fetchall()
    return JSONResponse([{"id": r["id"], "title": r["title"], "authors": r["authors"]} for r in rows])


@router.get("/items/{item_id}/copy-template")
async def copy_template(item_id: row_ids.RowId, _=Depends(require_role("editor"))):
    """Copyable-field subset of an item for manual-add prefill (#19).

    The field set is `item_template.COPYABLE_FIELDS`, which /scan's `?from={id}`
    panel prefill also reads (#120) — one declaration, two consumers, so they
    cannot drift.
    """
    with get_db() as db:
        fields = item_template.copyable_fields(db, item_id)
    if fields is None:
        return JSONResponse({"error": i18n.gettext("Not found")}, status_code=404)
    return JSONResponse(fields)


@router.get("/search")
async def search_items(
    request: Request,
    page: Annotated[int, Query(ge=row_ids.SQLITE_INT_MIN, le=MAX_PAGE)] = 1,
    per_page: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    _=Depends(require_role("viewer")),
):
    """Search/filter items. Returns HTMX fragment of item cards.

    Filter values are read from the query string via the registry rather than
    declared as parameters here — a filter added to `app/browse_filters.py`
    then needs no change in this signature. Everything is a plain string; the
    registry owns the per-filter parsing (`location_filter` casts to int, and
    `owned` is tri-state).
    """
    templates = request.app.state.templates

    values = browse_query.read_browse_values(request.query_params)
    refusal = items_browse.type_selection_refusal(values)
    if refusal is not None:
        return refusal
    sort = values["sort"]
    view = values["view"]
    offset = (max(page, 1) - 1) * per_page

    with get_db() as db:
        # One snapshot for the count, the rows and the menus (G228).
        db.execute("BEGIN")
        result = browse_query.page(db, values, page=page, per_page=per_page)
        items, total, tags_by_item = result.rows, result.total, result.tags_by_item
        credits_by_item = card_credits.for_items(db, items)
        content_matches = item_contents.matches(db, [i["id"] for i in items], values["q"])

        # Cross-filter counts for dropdowns (page 1 only). Each group is the
        # same where-clause with its own filter excluded, so the number beside
        # an option says what selecting it would yield. Shared with /browse so
        # the two routes cannot disagree.
        counts = browse_counts.filter_counts(db, values, total) if page <= 1 else None
        search_links = custom_links.for_search(db, values["q"]) if page <= 1 else []

    has_more = (offset + per_page) < total

    load_more_url = browse_query.load_more_url(values, page + 1)

    # Page 1: full grid wrapper. Page 2+: just cards/rows (appended via outerHTML swap on load-more).
    if page <= 1:
        template = "fragments/item_grid.html"
    elif view == "list":
        template = "fragments/item_rows_page.html"
    else:
        template = "fragments/item_cards_page.html"

    from datetime import datetime, timedelta
    ctx = {
        "items": items,
        "card_credits": credits_by_item,
        "content_matches": content_matches,
        "tags_by_item": tags_by_item,
        "media_types": MEDIA_TYPES,
        "has_more": has_more,
        "load_more_url": load_more_url,
        "page": page,
        "total": total,
        "has_filters": browse_filters.has_active_filters(values), "active_sort": sort,
        "search_links": search_links,
        "search_text": values["q"].strip(),
        "seven_days_ago": (datetime.now(tz=None) - timedelta(days=7)).strftime("%Y-%m-%d"),
    }
    ctx.update(cross_library.browse_context(request.state.user, request.query_params, values["q"], page))
    if counts:
        ctx.update(counts)
        ctx["render_oob_counts"] = True

    return templates.TemplateResponse(request, template, ctx)


@router.post("/items/bulk-update")
async def bulk_update(request: Request, _=Depends(require_role("admin"))):
    """Bulk update multiple items with the same field values."""
    data = await json_object(request)
    raw_ids, updates = (data or {}).get("item_ids"), (data or {}).get("updates")
    # A boolean is a flag, never a shelf: `true` would be location 1 (G182).
    if data is None or (updates and not (
            isinstance(updates, dict) and not isinstance(updates.get("location_id"), bool)
            and all(v is None or isinstance(v, (str, int)) for v in updates.values()))):
        return JSONResponse({"ok": False, "message": i18n.gettext("Invalid request")}, status_code=400)
    if not raw_ids or not updates:
        return {"ok": False, "message": i18n.gettext("No items or updates specified")}
    item_ids = row_ids.id_list(raw_ids, BULK_VISIBILITY_MAX)
    if item_ids is None:
        return {"ok": False, "message": i18n.gettext("Invalid item IDs")}

    allowed = {"media_type", "location_id", "reading_status", "owned", "wishlisted", "series_name", "language", "disc_format"}
    filtered = {k: v for k, v in updates.items() if k in allowed}
    if not filtered:
        return {"ok": False, "message": i18n.gettext("No valid fields to update")}
    if "disc_format" in filtered:
        # The raw updates, so a field dropped above refuses the request too.
        return items_common.bulk_set_disc_format(item_ids, updates)

    if "series_name" in filtered:
        if filtered["series_name"] == "__clear__":
            filtered["series_name"] = None
        elif not str(filtered["series_name"]).strip():
            return {"ok": False, "message": i18n.gettext("Series name cannot be empty")}
        else:
            # Stored stripped, as every other series write does: the detail
            # page strips the URL name, so a padded name would list but 404.
            filtered["series_name"] = str(filtered["series_name"]).strip()

    if "language" in filtered:
        lang = str(filtered["language"] or "").strip()
        filtered["language"] = None if lang in ("", "__clear__") else lang

    placeholders = ",".join("?" for _ in item_ids)

    with get_db() as db:
        if "owned" in filtered or "series_name" in filtered:
            # The funnel reads which items are unowned, or not yet in the
            # series, before it writes, and the two must see one state (G18).
            db.execute("BEGIN IMMEDIATE")
        old_series_names = []
        if "series_name" in filtered:
            old_series_names = [
                r["series_name"] for r in db.execute(
                    f"SELECT DISTINCT series_name FROM items_live WHERE id IN ({placeholders})",
                    item_ids,
                ).fetchall()
            ]

        try:
            if "owned" in filtered:
                # Same coercion the funnel applies to "owned" itself (issue
                # #125) — an invalid value raises InvalidOwned here, caught
                # below exactly as it would be if raised inside the funnel,
                # so the error contract is unchanged. A submitted
                # "wishlisted" is passed straight through to the funnel
                # rather than derived from "owned" — `_pop_wishlisted`
                # judges it and `_refuse_owned_wishlist` refuses the
                # combination (and a wishlisted=true over a selection that
                # includes an owned row) whole, before any write (G96).
                coerced = item_write._coerce_owned(filtered["owned"])
                filtered["owned"] = coerced
            updated = update_items_fields(db, item_ids, filtered, joins=series_defaults.BY_HAND)
        except ItemValueError as e:
            return {"ok": False, "message": str(e)}

        if old_series_names:
            gc_orphaned_series_meta(db, *old_series_names)

    return {"ok": True, "updated": updated}


# Above update_item: its POST /items/{item_id} would match this path (G119).
@router.post("/items/bulk-visibility")
async def bulk_visibility(request: Request, _=Depends(require_role("editor"))):
    """Mark a Browse selection private or visible again (row 14d). Members too."""
    data = await json_object(request) or {}
    # Strict ids, as bulk-tags (G182, DR1).
    raw_ids = row_ids.id_list(data.get("item_ids"), BULK_VISIBILITY_MAX)
    if raw_ids is None:
        return JSONResponse({"ok": False, "message": i18n.gettext("Invalid item IDs")}, status_code=400)
    if not raw_ids:
        return JSONResponse({"ok": False, "message": i18n.gettext("No items selected")}, status_code=400)
    with get_db() as db:
        # Liveness and the write share the lock, so a stale selection never
        # writes to a row trashed meanwhile (G18). items_live also drops
        # another library's ids. Nothing logs in here (G3).
        db.execute("BEGIN IMMEDIATE")
        try:
            fields = validate_item_fields(db, {"visibility": data.get("visibility")})
            marks = ",".join("?" for _ in raw_ids)
            live = [r["id"] for r in db.execute(
                f"SELECT id FROM items_live WHERE id IN ({marks})", raw_ids).fetchall()]
            updated = update_items_fields(db, live, fields)
        except ItemValueError as e:
            db.rollback()
            return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
    return {"ok": True, "updated": updated}


@router.post("/items/merge")
async def merge_items(request: Request, _=Depends(require_role("admin"))):
    """Merge multiple items into one, keeping the first as primary.

    `own_each: true` is the Duplicates page's "I own both of these". Anything
    else, or nothing, means that the records may be one object entered twice.
    """
    data = await json_object(request)
    if data is None:
        return JSONResponse({"ok": False, "message": i18n.gettext("Invalid request")}, status_code=400)
    keep_id, merge_ids = data.get("keep_id"), data.get("merge_ids")
    if not keep_id or not merge_ids:
        return {"ok": False, "message": i18n.gettext("Specify keep_id and merge_ids")}
    if row_ids.id_list([keep_id], 1) is None or row_ids.id_list(merge_ids, BULK_VISIBILITY_MAX) is None:
        return {"ok": False, "message": i18n.gettext("Invalid item IDs")}

    # Drop the kept row and repeats before anything is written. Both end in
    # `DELETE FROM items WHERE id = keep_id` in `merge_into`, destroying the
    # row the caller asked to keep (#86).
    targets = list(dict.fromkeys(mid for mid in merge_ids if mid != keep_id))
    if not targets:
        return {"ok": False, "message": i18n.gettext("Cannot merge an item into itself")}

    with get_db() as db:
        # Everything below is decided from rows another request can change, so
        # the lock comes before the first read (G18). Nothing logs in here (G3).
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM items_live WHERE id = ?", (keep_id,)).fetchone():
            return {"ok": False, "message": i18n.gettext("Primary item not found")}

        # Refuse before writing anything: the merge is one transaction, and a
        # kept row holding two open loans is a state no surface can show.
        on_loan = item_merge.active_loan_ids(db, [keep_id, *targets])
        if len(on_loan) > 1:
            titles = [
                row["title"]
                for row in db.execute(
                    "SELECT title FROM items_live WHERE id IN "
                    f"({','.join('?' for _ in on_loan)}) ORDER BY id",
                    sorted(on_loan),
                ).fetchall()
            ]
            return {
                "ok": False,
                "message": i18n.gettext("Cannot merge items that are both on loan: %(titles)s. Check one in first.")
                           % {"titles": ", ".join(f'"{t}"' for t in titles)},
            }

        if message := item_merge.borrowed_refusal(db, [keep_id, *targets]):
            return {"ok": False, "message": message}

        own_each = data.get("own_each") is True
        if own_each:
            item_merge.give_each_a_copy(db, [keep_id, *targets])

        merged_covers = []  # one entry for each row that was merged
        for mid in targets:
            try:
                cover = item_merge.merge_into(db, keep_id, mid)
                if cover is not None:
                    merged_covers.append(cover)
            except ItemValueError as e:
                # Undo the targets already merged: a plain return commits,
                # and the client is told nothing was (duplicate-audit B1).
                db.rollback()
                # Name the row: the loop stops on the first bad one, and a
                # multi-row merge otherwise reports a value with no way to
                # tell which item carried it. Read after the rollback, which
                # brings the row back whatever the merge had done to it.
                other = db.execute("SELECT title FROM items_live WHERE id = ?", (mid,)).fetchone()
                return {
                    "ok": False,
                    "message": i18n.gettext("Cannot merge \"%(title)s\" (#%(id)s): %(reason)s")
                               % {"title": other["title"] if other else "", "id": mid, "reason": e},
                    "item_id": mid,
                }
        if own_each:
            item_merge.settle_primary(db, keep_id)
        # Last, and only once nothing can be refused: it writes a file, which
        # a rollback would not undo, and it commits.
        item_merge.copy_cover(db, keep_id, merged_covers)

    # The count is what was actually merged, not what was asked for: an id that
    # named no row used to be reported as a success.
    return {"ok": True, "merged": len(merged_covers)}


@router.post("/items/{item_id}")
async def update_item(request: Request, item_id: row_ids.RowId, _=Depends(require_role("editor"))):
    form = await request.form()
    refusal = await _save_edit(item_id, form)
    return item_edit_answer.answer(request, item_id, form.get("from"), refusal)


async def _save_edit(item_id: int, form) -> Refusal | None:
    """Save the edit form: None, or why nothing was saved. The answer is drawn by
    the caller, because most refusals leave from inside the write block (G112)."""
    fields = {}
    pushed_item = None
    drawn_empty = str(form.get("drawn_empty") or "").split()
    if not str(form.get("title", "-")).strip():
        return Refusal("blank_title")
    try:
        for key in ("title", "subtitle", "authors", "isbn", "upc", "media_type", "publisher",
                    "publish_year", "page_count", "description", "series_name",
                    "series_position", "narrator", "duration_mins", "location_id", "notes",
                    "reading_status", "date_started", "date_finished", "owned", "wishlisted",
                    "platform", "manual_value", "language", "asin",
                    "min_players", "max_players", "min_age", "piece_count", "original_title",
                    "disc_format"):
            val = form.get(key)
            if val == "" and key in drawn_empty:
                continue  # empty when drawn and still empty: keep what was filled in since
            if val is not None:
                if key == "wishlisted":
                    # Independent of `owned` (#125): the form posts it on its
                    # own, and an absent key leaves membership alone (G87).
                    if val not in ("0", "1"):
                        return Refusal("invalid_wishlisted")
                    fields[key] = val == "1"
                elif key == "series_position":
                    # Blank clears the number and its label together (#206).
                    fields["series_position"], fields["series_label"] = series_number.parse(val)
                elif val == "" and key != "owned":
                    fields[key] = None
                elif key in ("publish_year", "page_count", "duration_mins", "location_id",
                             "min_players", "max_players", "min_age"):
                    fields[key] = numbers.whole(val)
                    if fields[key] is None:
                        return Refusal("invalid_number")
                elif key == "manual_value":
                    fields[key] = numbers.amount(val)
                    if fields[key] is None:
                        return Refusal("invalid_number")
                elif key == "owned":
                    fields[key] = int(val) if val else 0
                else:
                    fields[key] = val
    except (TypeError, ValueError):
        # A non-numeric year/count/value used to be a 500.
        return Refusal("invalid_number")

    # Visibility (row 14d): absent or empty leaves it, never NULL (G89). An
    # unchanged `household` is dropped, so a stale form cannot undo a later
    # private (codex-R1). `private` is always written, so a stale private form
    # re-hides an item revealed since: the rule only tightens (diff review DR2).
    vis = form.get("visibility")
    if vis:
        if vis not in item_write.VISIBILITIES:
            return Refusal(item_write.InvalidVisibility.code)
        if vis == "private" or vis != form.get("original_visibility"):
            fields["visibility"] = vis
    # Rating: same stale-form rule — an unchanged value is dropped (rating.form_change).
    changed, new_rating = rating.form_change(form.get("rating"), form.get("original_rating"))
    if changed:
        fields["rating"] = new_rating

    # Cover upload: validated here, written only after every refusal below
    # has had its chance — a refused save must not touch the file (#127).
    cover_content = None
    cover_file = form.get("cover")
    if cover_file and hasattr(cover_file, "read"):
        content = await cover_file.read(covers.MAX_COVER_SIZE + 1)
        if content and len(content) > 100 and covers.validate_uploaded_cover(content):
            cover_content = content
            fields["cover_path"] = f"covers/{item_id}.jpg"

    # Asked before the lock: a cold flag cache opens a connection (G112).
    lending = feature_enabled("lending")
    if not fields and not (lending and form.get("borrowed")):
        return None

    with get_db() as db:
        # The lock first (G18, G217): the status/date snapshot below decides
        # whether the push is scheduled, so it and the write are one
        # transaction (codex-B6). No await runs inside this block (G112).
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT isbn, upc, media_type, series_name, reading_status, date_started, "
            "date_finished, location_id, min_players, max_players, platform, disc_format, "
            "min_age, piece_count, narrator, asin, owned FROM items_live WHERE id = ?",
            (item_id,),
        ).fetchone()
        # Missing or in Trash — a stale edit form must not write to either.
        if row is None:
            return item_edit_answer.NOT_FOUND
        old_series_name = row["series_name"]
        # A number kept by `drawn_empty` belongs to the stored series. Under another
        # name it is wrong, so the form's empty number is saved with the name.
        if (form.get("series_position") == "" and "series_name" in fields
                and fields["series_name"] != old_series_name):
            fields["series_position"] = fields["series_label"] = None

        # #87: the edit form re-posts every named control on every save,
        # including a stored ISBN/UPC that predates the validator — which
        # otherwise bounces *every* save on that row, even a title-only fix.
        # Exempt an identifier from validation only when it is BOTH
        # unchanged from the stored value AND the validator would refuse
        # it. Plain "unchanged" is too broad: a valid-but-unchanged ISBN
        # still has to reach the funnel below, because canonical_isbn_pair
        # rewrites isbn10 from isbn, and 8 rows in the real DB hold a valid
        # isbn13 with a stale/wrong stored isbn10 that this repairs. Only
        # dropping the key when the value is also refused keeps that repair
        # intact. Dropping the key here also means the upc_conflict lookup
        # and the funnel's UNIQUE(isbn, media_type) path never see it —
        # correct, since an unchanged identifier cannot newly collide, but
        # worth re-reading if a future branch is added below this guard
        # that answers the same "did this identifier change" question (G68).
        if (fields.get("isbn") is not None and fields["isbn"] == row["isbn"]
                and isbn_svc.canonical_isbn_pair(fields["isbn"]) is None):
            del fields["isbn"]
        if (fields.get("upc") is not None and fields["upc"] == row["upc"]
                and not upc_svc.canonical_retail_barcode(fields["upc"])[0]):
            del fields["upc"]
        # A blank location over a blank one is no change. Writing it would clear
        # the primary copy's shelf, which can be set while the item's is not.
        # An absent key never reaches `fields`, so it stays a different answer.
        # The same shelf again is no change either on an item with no live copy:
        # writing it would create one. With a copy it repairs one that disagrees.
        if "location_id" in fields and fields["location_id"] == row["location_id"] and (
                row["location_id"] is None or not db.execute(
                    "SELECT 1 FROM copies_live WHERE item_id = ?", (item_id,)).fetchone()):
            del fields["location_id"]

        borrowing = None
        if lending:
            try:
                borrowing = borrowings.form_change(db, row, item_id, fields, form)
            except borrowings.Refused as e:
                return Refusal(e.code)

        if not fields and borrowing is None:
            return None

        # A finish before the start is the read editor's refusal too. Judged on
        # the dates the row would hold, and only when this save moves one, so a
        # row already inverted does not bounce every unrelated edit.
        if any(k in fields and fields[k] != row[k] for k in ("date_started", "date_finished")):
            if reading.start_after_end(
                    fields["date_started"] if "date_started" in fields else row["date_started"],
                    fields["date_finished"] if "date_finished" in fields else row["date_finished"]):
                return Refusal("date_order")
            if fields.get("date_finished") != row["date_finished"] and reading.in_future(fields.get("date_finished")):
                return Refusal("finish_future")

        # Retail barcodes are normal edit fields, but their storage identity is
        # canonical EAN-13. Bookland 978/979 carriers remain ISBN-only.
        if "upc" in fields:
            valid_upc, canonical_upc = upc_svc.canonical_retail_barcode(fields["upc"])
            if not valid_upc:
                return Refusal("invalid_upc")
            fields["upc"] = canonical_upc

        # The user's value: refuse, never drop (G72). Clearing stores NULL.
        if fields.get("asin") is not None:
            cleaned_asin = isbn_svc.clean_asin(fields["asin"])
            if cleaned_asin is None:
                return Refusal("invalid_asin")
            fields["asin"] = cleaned_asin

        if fields.get("media_type"):
            fields["media_type"] = canonical_media_type(fields["media_type"])
        # After the canonical type: an old form's `kids_book` is no change of type.
        refusal = edit_form.settle(db, row, fields, form, drawn_empty)
        if refusal:
            return Refusal(refusal)

        # Keep the same duplicate identity rule used by normal scan/add:
        # a retail barcode may repeat across media types, never within one.
        if fields.get("upc"):
            effective_media_type = fields.get("media_type")
            if effective_media_type is None:
                effective_media_type = row["media_type"]
            conflict = db.execute(
                "SELECT id FROM items_live WHERE upc = ? AND media_type = ? AND id != ? LIMIT 1",
                (fields["upc"], effective_media_type, item_id),
            ).fetchone()
            if conflict:
                return Refusal("upc_conflict")

        # The form posts `isbn` every time, so an edit that changes it now
        # rewrites isbn10 too — #54's second half.
        try:
            update_item_fields(db, item_id, fields, joins=series_defaults.BY_HAND)
        except IdentifierInTrash as e:
            return Refusal(e.code, trashed=e.item_id)
        except ItemValueError as e:
            return Refusal(e.code)
        except sqlite3.IntegrityError as e:
            # Another live item holds the ISBN, or the UPC this row kept.
            if item_write.live_conflict(e):
                return Refusal(item_write.live_conflict(e))
            raise

        # After the item, so that its location is cleared last, and so that a
        # loan of an item that was bought has already ended.
        if borrowing is not None:
            borrowing.apply(db, item_id)

        # Hardcover cares about status and the two dates, and about a rating
        # change; the post-write row carries the reader's own link (codex-R7).
        reading_moved = any(
            k in fields and fields[k] != row[k]
            for k in ("reading_status", "date_started", "date_finished"))
        if reading_moved or changed:
            pushed_item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()

        # Guarded: `fields` only carries series_name when the form submitted it
        # (a cover-only or partial POST omits it entirely).
        if "series_name" in fields and old_series_name:
            new_series_name = fields["series_name"]
            if series_names.key(old_series_name) != series_names.key(new_series_name or ""):
                gc_orphaned_series_meta(db, old_series_name)

        # Inside the block: a failed write rolls the row update back (G118).
        if cover_content is not None:
            covers.write_uploaded_cover(item_id, cover_content)

    # After the block has closed (G112): a fire-and-forget push of what changed.
    if pushed_item is not None:
        items_common.schedule_hardcover_push(pushed_item, rating_changed=changed)

    return item_edit_answer.LOAN_ENDED if borrowing and borrowing.action == "ended" else None


@router.post("/items/{item_id}/reading-status")
async def set_reading_status(request: Request, item_id: row_ids.RowId, status: str = Form(""), _=Depends(require_role("viewer"))):
    """Quick-toggle reading status from detail or browse page."""
    templates = request.app.state.templates
    # `""` is the clear action; anything else is the funnel's to judge (#54).
    reading_status = status or None
    from datetime import date
    today = date.today().isoformat()

    with get_db() as db:
        # The write lock first (G18): the dates rest on `old` and the open read.
        db.execute("BEGIN IMMEDIATE")
        old = membership.actor_is_member(db) and db.execute(
            "SELECT reading_status, date_started FROM items_live WHERE id = ?", (item_id,)).fetchone()
        if not old:
            db.rollback()
            message = i18n.gettext("Not found")
            return HTMLResponse(message, 404, {"HX-Trigger": items_common._toast_header(message, "error")})
        reader = household.scope_user(db)
        updates = {"reading_status": reading_status, **reading.stamped_dates(
            old["reading_status"], reading.has_open_read(db, reader, item_id), status, today,
            started=old["date_started"])}
        if (old["reading_status"] or None) != reading_status:  # the same status again writes nothing
            try:
                with reading.reconciled() as touched:
                    update_item_fields(db, item_id, updates)
            except ItemValueError as e:
                # An HTMX fragment endpoint with no fragment: the message is the body.
                return HTMLResponse(str(e), status_code=400)
            if status == "dnf":  # the read this write closed or made, never an old one
                reading.stamp_end(db, reader, touched.get(item_id), today)

        item = db.execute(
            "SELECT i.*, l.name as location_name FROM items_live i "
            "LEFT JOIN locations_live l ON i.location_id = l.id WHERE i.id = ?",
            (item_id,),
        ).fetchone()

        # The fragment is rendered from here as well as from
        # pages.item_detail; both must pass the history (reading.history).
        reading_history = reading.history(db, item_id)
        finish_panel = finish_together.panel(db, item)

    # Fire-and-forget: push to Hardcover if linked; a retyped disc or game keeps its IDs
    if item["hardcover_user_book_id"] and item["media_type"] in BOOK_MEDIA_TYPES:
        background.spawn(_push_status_to_hardcover(item_id, status))

    label = status_labels(item["media_type"]).label(status)
    message = i18n.gettext("Status: Cleared")
    if label:
        message = i18n.gettext("Status: %(status)s") % {"status": i18n.gettext(label)}
    resp = templates.TemplateResponse(
        request, "fragments/reading_status.html",
        {"item": item, "reading_history": reading_history, "finish_panel": finish_panel},
    )
    resp.headers["HX-Trigger"] = items_common._toast_header(message, events=("reads-changed",))
    # Clear status is gone with its status; every other button is still there.
    return items_common.with_focus(resp, None if status else f"status-want-to-read-{item_id}")


async def _push_status_to_hardcover(item_id: int, status: str):
    """Background task: push the item's current reading state to the toggling
    user's Hardcover account. `status` is unused — the push sends the state it
    reads under its lock — and stays for the callers that pass it.
    Inherits the request's household and user scope (background.spawn copies context)."""
    await hardcover.push_reading_state(item_id)


@router.post("/items/{item_id}/fetch-synopsis")
async def fetch_synopsis(item_id: row_ids.RowId, _=Depends(require_role("editor"))):
    """Look up a description for an item that's missing one."""
    item = synopsis_svc.read(item_id)
    with get_db() as db:
        hc_token = get_setting(db, "hardcover_token")
        google_api_key = get_setting(db, "google_books_api_key")
    if not item:
        return {"ok": False, "message": i18n.gettext("Item not found")}

    refused: list[str] = []
    failed: list[str] = []
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        desc = await synopsis_svc.fetch_description(
            item["isbn"], item["title"], item["authors"], client,
            hc_token=hc_token, google_api_key=google_api_key, subtitle=item["subtitle"],
            series_name=item["series_name"], refused=refused, failed=failed)

    if synopsis_svc.store_if_empty(item_id, item, desc):
        return {"ok": True}
    if desc:
        return {"ok": False, "message": i18n.gettext(
            "The item changed during the search, so the synopsis was not saved. Try again.")}
    closest = synopsis_svc.closest_answer(refused)
    return {"ok": False, "message": synopsis_svc.miss_message(failed), **({"closest": closest} if closest else {})}


@router.get("/synopses/backfill/stream")
async def backfill_synopses_stream(request: Request, _=Depends(require_role("admin"))):
    """SSE endpoint: fetch descriptions for all book-family items missing one."""
    placeholders = ",".join("?" * len(synopsis_svc.SYNOPSIS_MEDIA_TYPES))
    with get_db() as db:
        items = db.execute(
            f"SELECT id, isbn, title FROM items_live "
            f"WHERE (description IS NULL OR description = '') "
            f"AND media_type IN ({placeholders}) ORDER BY id",
            synopsis_svc.SYNOPSIS_MEDIA_TYPES,
        ).fetchall()
        hc_token = get_setting(db, "hardcover_token")
        google_api_key = get_setting(db, "google_books_api_key")

    if not items:
        async def empty_stream():
            yield f"data: {json.dumps({'type': 'done', 'success': 0, 'failed': 0, 'total': 0})}\n\n"
        return StreamingResponse(empty_stream(), media_type="text/event-stream")

    queue: asyncio.Queue = asyncio.Queue()

    async def run_backfill():
        results = {"success": 0, "failed": 0, "total": len(items)}
        try:
            # The idle connection keeps the WAL open between the items (G264).
            with get_db():
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                    for i, listed in enumerate(items, 1):
                        status, item = "not found", None
                        try:
                            # Read at its turn: the run is long, and the item may
                            # have a synopsis by now, or be gone.
                            item = synopsis_svc.read(listed["id"])
                            if item and item["description"]:
                                status = "found"
                            elif not item or item["media_type"] not in synopsis_svc.SYNOPSIS_MEDIA_TYPES:
                                status = "skipped"
                            else:
                                desc = await synopsis_svc.fetch_description(
                                    item["isbn"], item["title"], item["authors"], client,
                                    hc_token=hc_token, google_api_key=google_api_key, subtitle=item["subtitle"],
                                    series_name=item["series_name"])
                                if synopsis_svc.store_if_empty(listed["id"], item, desc):
                                    status = "found"
                                elif desc:
                                    status = "skipped"  # found, but not for the item as it is now
                        except Exception:
                            logger.exception("Synopsis fetch failed for item %d", listed["id"])
                        results["success" if status == "found" else "failed"] += 1
                        shown = item or listed
                        await queue.put({
                            "type": "progress", "current": i, "total": len(items),
                            "title": shown["title"] or shown["isbn"], "status": status,
                        })

            await queue.put({"type": "done", **results})
        except Exception:
            logger.exception("Synopsis backfill failed")
            await queue.put({"type": "error", "message": i18n.gettext("Synopsis backfill failed — check server logs")})

    async def event_stream():
        task = asyncio.create_task(run_backfill())
        try:
            while True:
                msg = await queue.get()
                yield f"data: {json.dumps(msg)}\n\n"
                if msg["type"] in ("done", "error"):
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.delete("/items/{item_id}")
async def delete_item(request: Request, item_id: row_ids.RowId, _=Depends(require_role("editor"))):
    """Move one item to Trash. Reversible from the Trash page: its copies,
    loans, tags, links and scan history stay attached and return with it.
    A second call on the same id is a no-op and still answers 200."""
    with get_db() as db:
        row = db.execute("SELECT title FROM items_live WHERE id = ?", (item_id,)).fetchone()
        title = row["title"] if row else ""
        moved = item_write.trash_item(db, item_id)
    resp = HTMLResponse('{"ok": true}', headers={"Content-Type": "application/json"})
    if not moved:  # another tab was first: nothing to report
        return resp
    message = i18n.gettext("Moved to Trash: %(title)s") % {"title": title[:50]}
    if request.headers.get("HX-Request") == "true":
        # The item page goes to Browse at once, and a toast would go with it.
        next_page.say(request, resp, message)
    else:
        resp.headers["HX-Trigger"] = items_common._toast_header(message)
    return resp


@router.get("/recent-scans")
async def recent_scans(
    request: Request,
    mode: str = "add",
    _=Depends(require_role("editor")),
):
    """Return recent scan results filtered by mode. Returns HTMX fragment."""
    templates = request.app.state.templates
    with get_db() as db:
        scans = db.execute(
            "SELECT sl.*, i.id AS live_item_id, i.title, i.authors, i.cover_path "
            "FROM scan_log_live sl LEFT JOIN items_live i ON sl.item_id = i.id "
            "WHERE sl.mode = ? ORDER BY sl.created_at DESC LIMIT 20",
            (mode,),
        ).fetchall()
    return templates.TemplateResponse(
        request, "fragments/recent_scans.html", {"recent_scans": scans},
    )


@router.post("/igdb/test-key")
async def test_igdb_key(request: Request, _=Depends(require_server_admin())):
    """Test IGDB (Twitch) credentials."""
    data = await json_object(request)
    client_id, client_secret = ((data or {}).get(k) or "" for k in ("client_id", "client_secret"))
    if data is None or not (isinstance(client_id, str) and isinstance(client_secret, str)):
        return JSONResponse({"ok": False, "message": i18n.gettext("Invalid request")}, status_code=400)
    if not client_id or not client_secret:
        # Masked fields post empty — fall back to the stored credentials
        with get_db() as db:
            client_id = client_id or get_setting(db, "igdb_client_id")
            client_secret = client_secret or get_setting(db, "igdb_client_secret")
    if not client_id or not client_secret:
        return {"ok": False, "message": i18n.gettext("Both Client ID and Client Secret are required")}
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        return await igdb.test_credentials(client_id, client_secret, client)
