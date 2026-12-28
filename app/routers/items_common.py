"""Item helpers shared by the item routers and by services.

`app/routers/items.py` was 2,481 lines and 30 routes — 38% of all router code,
flagged for splitting in two separate code reviews and growing +135 lines
between them. It is now four modules: this one plus `items_covers.py`,
`items_csv.py` and `items_catalog.py`.

What lives here is what more than one of them needs — metadata lookup, the
save path, cover resolution, the scan log — plus the pieces other packages
already reached into `items.py` for (`resolve_missing_cover` for
`services/cover_queue.py`, `_log_scan` and `_save_item` for `store.py` and
`intake.py`). `SORT_OPTIONS` moved to `app/services/browse_query.py`.

Import the *module* and call through it (`resolve_missing_cover(...)`)
rather than `from ... import resolve_missing_cover`. Tests patch these by
attribute, and a from-import binds a copy that patching cannot reach.
"""

import html
import json
import logging
import sqlite3
from contextlib import nullcontext

import httpx

from fastapi import Request
from fastapi.responses import HTMLResponse

from app import background, household, i18n
from app import config as app_config
from app.config import BOOK_MEDIA_TYPES, HTTP_TIMEOUT, MEDIA_TYPES, MUSIC_MEDIA_TYPES
from app.database import get_db, get_setting
from app.services import audnexus, covers, detect, dnb, googlebooks, hardcover, national, openlibrary, provider_result
from app.services import cover_fill, cover_queue
from app.services import authors as authors_svc
from app.services import cross_library, scan_outcome, title_lookup, title_match, upcitemdb
from app.services import upc as upc_svc
from app.services import isbn as isbn_svc
from app.services.item_write import ItemValueError, insert_item, update_items_fields
from app.services.item_write import update_item_fields as update_item_fields  # the two cover pickers call it here
from app.services import item_write  # promote_wishlisted (scan) — call through the module (patchable)
from app.services import fill_sessions, lists, restore_report, retail_review

logger = logging.getLogger(__name__)

def _toast_header(message: str, toast_type: str = "success", *, events=()) -> str:
    """The `HX-Trigger` JSON: one toast, plus each named event as a key (R10)."""
    return json.dumps({"showToast": {"message": message, "type": toast_type},
                       **{e: True for e in events}})


def _added_toast(title: str, status: str, mode: str, *, cover_failed: bool = False) -> str:
    """The toast header for an add by title or by hand; `status` is its card's.

    `cover_failed` says the chosen cover was not saved, as a warning."""
    if mode != "wishlist":
        text = (i18n.gettext("Added: %(title)s — cover could not be saved") if cover_failed
                else i18n.gettext("Added: %(title)s"))
    elif status == "restored":
        text = i18n.gettext("Restored from Trash: %(title)s")
    else:
        text = (i18n.gettext("Added to wishlist: %(title)s — cover could not be saved") if cover_failed
                else i18n.gettext("Added to wishlist: %(title)s"))
    return _toast_header(text % {"title": title[:50]}, "warning" if cover_failed else "success")


def _refused_add(request: Request, code: str, message: str):
    """A refused add by hand: its error card, and a toast of the same sentence,
    because the card can be out of sight below the panel."""
    resp = request.app.state.templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "error", "isbn": code, "message": message},
    )
    resp.headers["HX-Trigger"] = _toast_header(message, "error")
    return resp


def _needs_settings(message: str) -> HTMLResponse:
    """The line in place of search results when a provider has no key.

    `message` is translated and holds `%(settings)s`, where the link goes."""
    link = (f'<a href="{app_config.BASE_PATH}/settings" class="text-shelf-accent2 underline">'
            f'{html.escape(i18n.gettext("Settings"))}</a>')
    return HTMLResponse(f'<p class="text-sm text-shelf-error">{html.escape(message) % {"settings": link}}</p>')


async def _lookup_metadata(isbn13: str, hc_token: str | None, client: httpx.AsyncClient,
                           *, google_api_key: str | None = None, preview: bool = False
                           ) -> tuple[dict | None, str, dict, provider_result.ProviderResult]:
    """Look up book metadata across sources.

    Returns `(metadata, source, hc_ids, cascade)`. Every source answers as a
    `ProviderResult`; `cascade` is `combine` over the legs that actually ran,
    so one value carries what the whole cascade reported — including a leg the
    cascade short-circuited past on an earlier hit. `scan_outcome` projects
    the card's state from it; the callers with no card ignore it.
    """
    metadata = None
    source = "manual"
    legs: list[provider_result.ProviderResult] = []

    # National-bibliography routing: for registration groups with an
    # authoritative national source (e.g. 978-3 -> DNB), consult it before
    # the general cascade. A miss falls through unchanged. This leg is
    # conditional — most ISBNs route to no national provider at all.
    national_result: provider_result.ProviderResult | None = None
    provider = national.provider_for(isbn13)
    if provider:
        national_result = await provider.lookup(isbn13, client)
        legs.append(national_result)
        if national_result.found:
            metadata = national_result.payload
            source = national_result.provider

    if not metadata:
        ol_result = await openlibrary.lookup(isbn13, client)
        legs.append(ol_result)
        if ol_result.found:
            metadata = ol_result.payload
            source = "openlibrary"

    hc_ids = {}
    hc_result = None
    if not metadata and hc_token:
        hc_result = await hardcover.lookup_by_isbn(isbn13, client, token=hc_token)
        legs.append(hc_result)
        if hc_result.found:
            metadata = hc_result.payload
            source = "hardcover"
            hc_ids = {
                "hardcover_book_id": metadata.get("hardcover_book_id"),
                "hardcover_edition_id": metadata.get("hardcover_edition_id"),
            }

    if not metadata:
        gb_result = await googlebooks.lookup(isbn13, client, api_key=google_api_key)
        legs.append(gb_result)
        if gb_result.found:
            metadata = gb_result.payload
            source = "google"

    # Enrich with Hardcover data if primary source didn't have series/description
    # A preview never retries a Hardcover miss to enrich a later Google hit.
    if metadata and hc_token and source != "hardcover" and (not preview or hc_result is None):
        if not metadata.get("series_name") or not metadata.get("description"):
            hc_enrich_result = await hardcover.lookup_by_isbn(isbn13, client, token=hc_token)
            legs.append(hc_enrich_result)
            if hc_enrich_result.found and (not preview or retail_review.agrees(metadata, hc_enrich_result.payload)):
                hc_data = hc_enrich_result.payload
                # Hardcover's name wins: its completeness check looks a series up by it
                if hc_data.get("series_name"):
                    position = hc_data.get("series_position")
                    known = metadata.get("series_name") or ""
                    if position is None and known.casefold() == hc_data["series_name"].casefold():
                        position = metadata.get("series_position")  # Hardcover has no volume for it
                    metadata["series_name"] = hc_data["series_name"]
                    metadata["series_position"] = position
                if hc_data.get("description") and not metadata.get("description"):
                    metadata["description"] = hc_data["description"]
                hc_ids = {
                    "hardcover_book_id": hc_data.get("hardcover_book_id"),
                    "hardcover_edition_id": hc_data.get("hardcover_edition_id"),
                    "cover_url": hc_data.get("cover_url"),
                    # What the record is called, for Photo Intake's volume check.
                    "title": hc_data.get("title"),
                    "subtitle": hc_data.get("subtitle"),
                }

    # Last, so the DNB gets a second request only when nobody else named a series
    if metadata and source == "dnb" and not metadata.get("series_name"):
        metadata.update(await dnb.ebook_series(metadata, client))

    if not metadata and not preview:  # Do not record a review's ISBN in the log.
        level, summary = scan_outcome.cascade_log(legs)
        logger.log(level, "No metadata for ISBN %s: %s", isbn13, summary)
    return metadata, source, hc_ids, provider_result.combine(legs, provider="isbn-cascade")

def _save_item(metadata: dict, isbn13: str, media_type: str, location_id: int | None,
               source: str, hc_ids: dict, *, owned: bool = True, db=None) -> int:
    """Insert from scan metadata; `isbn13` is boundary-validated by every
    caller, and the funnel derives `isbn10`. Returns the new item ID.

    `owned=False` is wishlist mode, and it rides the **insert** rather than a
    second transaction that demotes afterwards. A restoring funnel has to be
    told the caller's ownership intent: it applies that intent to the row it
    brings back, and a post-hoc demote would restore an owned item and then
    demote it. It also closes the window where a crash between the two
    transactions left an owned row behind.

    `db` is a caller's connection that already holds the write lock, so its
    last duplicate check and this insert are one transaction (G18). Without
    one this opens its own.
    """
    extra = {} if owned else {"owned": 0, "wishlisted": True}
    with get_db() if db is None else nullcontext(db) as conn:
        return insert_item(
            conn,
            **extra,
            title=metadata["title"],
            subtitle=metadata.get("subtitle"),
            authors=metadata.get("authors"),
            isbn=isbn13,
            media_type=media_type,
            publisher=metadata.get("publisher"),
            publish_year=metadata.get("publish_year"),
            page_count=metadata.get("page_count"),
            description=metadata.get("description"),
            series_name=metadata.get("series_name"),
            series_position=metadata.get("series_position"),
            location_id=location_id,
            source=source,
            language=metadata.get("language"),
            hardcover_book_id=hc_ids.get("hardcover_book_id"),
            hardcover_edition_id=hc_ids.get("hardcover_edition_id"),
        )

async def _fetch_preview_cover(isbn13: str, client: httpx.AsyncClient) -> str | None:
    """Try to grab an Amazon cover preview for manual-add fallback.

    Through the shared downloader (G11: final-URL check, capped read, image
    check). Timeout retries stay off: this runs on the scan request (#27).
    """
    isbn10 = isbn_svc.isbn13_to_isbn10(isbn13)
    if not isbn10:
        return None
    preview_url = f"https://images-na.ssl-images-amazon.com/images/P/{isbn10}.01._SCLZZZZZZZ_SX500_.jpg"
    name = f"preview_{isbn13}.jpg"
    if await covers._download(preview_url, name, client, retry_timeouts=False):
        return f"covers/{name}"
    return None

async def _search_isbn_for_item(title: str, authors: str | None, client) -> tuple[str | None, str | None]:
    """Find (isbn, cover_url) by field-scoped title/author search on Open
    Library. Field search finds alternate titles too ('1984' finds 'Nineteen
    Eighty-Four'), and it finds other volumes and longer titles, so the first
    answer that passes both the author check and `openlibrary.answers_for` is
    used; an item without an author takes none after one refused by its title.
    The ISBN is None when that answer is another edition of the work.

    Goodreads exports omit ISBNs for many editions (Kindle especially);
    this recovers one so the cover chain and future lookups can work.
    """
    with get_db() as db:
        search_lang = get_setting(db, "metadata_search_lang") or "en"

    first_author = (authors or "").split(",")[0].strip() or None
    results = await openlibrary.search_by_title_author(title, first_author, client, lang=search_lang)
    matches = [r for r in results if authors_svc.matches(authors, r.get("authors"))]
    answers = openlibrary.answers_for(title, matches, has_author=bool(first_author))
    if answers:
        return answers[0].get("isbn"), answers[0].get("cover_url")
    return None, None

async def resolve_missing_cover(
    item_id: int, client: httpx.AsyncClient, hints: dict | None = None, *, expected: dict | None = None
) -> str | None:
    """Find and store a cover for one item that has none.

    An item with an ISBN tries the standard cover chain first (Open Library
    covers -> Amazon -> Google Books). If that fails — or there is no ISBN —
    a title/author search finds the work's best-known edition instead; an
    answer with another title is not used, not even for its cover.
    LibraryThing tries verified English related editions only if that fails
    (imported and print-on-demand edition ISBNs often have no cover
    anywhere). A recovered ISBN is stored on ISBN-less items unless another
    item already holds it, and never on an item whose `source` is
    `photo_intake`. Confirm already ran this search for that item, and it may
    have refused this very ISBN because the lookup named another book. The
    item records no refusal, but its source is enough: only the accepted
    answer's cover is used. An audiobook with an ASIN asks Audnexus for the
    Audible edition's cover after any hint and before the ISBN chain.

    `hints` carries a caller's own cover inputs (`cover_url`, `cover_id`,
    `hardcover_cover_url`) — the scan path passes the ones it already looked
    up, so queueing its download does not change which sources get tried.
    With hints the first attempt runs even for an ISBN-less item, since a
    hinted `cover_url` alone can resolve it. `skip_title_search` is for exact
    provider images on non-book media: if that hinted image fails, the generic
    Open Library title/author recovery path must not guess a book cover.

    What a person saves meanwhile wins (`cover_fill`). The recovered ISBN is
    stored only when title, authors, ISBN, type and source are unchanged. The
    cover is stored only when the item is live, still has no cover, and still
    has what the cover was found by: ISBN, ASIN and type, and for the title
    search also title and authors. `expected` is what a queued job knew of the
    item; the job is dropped when the item no longer has those values.

    Returns the stored cover path, or None if nothing was found or stored.
    Items that already have a cover are left alone.
    """
    seen = cover_fill.read(item_id)
    if not seen or seen["cover_path"]:
        return None
    if expected and any(seen[name] != value for name, value in expected.items()):
        logger.info("Cover job for item %s was dropped: the item changed while it waited", item_id)
        return None

    # The job's own ISBN, not one it recovers below: `seen` takes that one, and
    # LibraryThing must not spend its lookups on it.
    isbn, media_type = seen["isbn"], seen["media_type"]
    staged = covers.Staged()  # one image, written by `attach` alone
    same = cover_fill.BY_EDITION
    found = None
    edition = None
    if hints:
        found = await covers.download_cover(
            item_id,
            isbn,
            hints.get("cover_url"),
            hints.get("cover_id"),
            client,
            hardcover_cover_url=hints.get("hardcover_cover_url"),
            into=staged,
        )
    if not found and seen["asin"] and media_type == "audiobook":
        found = await audnexus.cover_for_item(item_id, seen["asin"], client, into=staged)
    if not found and not hints and isbn:
        found = await covers.download_cover(item_id, isbn, None, None, client, into=staged)

    if not found:
        # The callers choose book types before they wait, and an item can be
        # retyped meanwhile: a disc must never get a novel's cover (G29).
        if (hints and hints.get("skip_title_search")) or media_type not in cover_queue.COVER_REQUEUE_MEDIA_TYPES:
            return None
        found_isbn, cover_url = await _search_isbn_for_item(seen["title"], seen["authors"], client)
        if seen["source"] == "photo_intake" or (
                found_isbn and not isbn and not cover_fill.store_isbn(seen, found_isbn)):
            found_isbn = None
        if cover_url:
            found = await covers.download_cover(item_id, None, cover_url, None, client, into=staged)
        elif found_isbn and not isbn:
            found = await covers.download_cover(item_id, found_isbn, None, None, client, into=staged)
        if found:
            same = cover_fill.BY_TITLE

    from app.services import librarything
    if not found and media_type in librarything.BOOK_TYPES and isbn:
        with get_db() as db:
            token = get_setting(db, "librarything_token")
            google_key = get_setting(db, "google_books_api_key")
        if token:
            found, edition = await librarything.download_cover(
                item_id, isbn, token, client, google_key, into=staged)

    if not found:
        return None
    return cover_fill.attach(seen, staged.content, same=same, touch=True, edition=edition)

def schedule_hardcover_push(item, *, rating_changed: bool = False) -> None:
    """Fire-and-forget: push the reader's state for `item` to their Hardcover account.

    `item` is the reader's own `items_live` row, read after the write, never a
    barcode match (whose `hardcover_user_book_id` is the physical row's).
    Only a linked book-family item is pushed; a retyped disc or game keeps its
    IDs and stays in Shelf. Call it after the caller's `with get_db()` block
    has closed, from a running event loop. The task inherits the request's
    household and user scope (`background.spawn` copies context).
    """
    if item is None or not item["hardcover_user_book_id"] or item["media_type"] not in BOOK_MEDIA_TYPES:
        return
    background.spawn(hardcover.push_reading_state(item["id"], rating_changed=rating_changed))


async def _enrich_import_covers(item_ids: list[int]) -> None:
    """Background task: hand off freshly imported items to the cover queue.
    Started by a request, so it inherits that request's household scope.

    Kept as an async function behind `background.spawn` at both call
    sites even though it no longer awaits any network I/O itself — the
    queue's own worker does the downloading. That preserves the
    fire-and-forget shape both call sites already rely on.

    Filters to book-ish media types before enqueueing (G29) — `enqueue_many`
    applies no filter itself, and this is the shared hand-off both
    producers (photo-intake confirm and CSV import) go through.
    """
    eligible = cover_queue.filter_cover_eligible(item_ids)
    queued = cover_queue.enqueue_many(eligible)
    if queued != len(item_ids):
        logger.info(
            "Queued %d of %d items for cover enrichment (non-book rows skipped)",
            queued, len(item_ids),
        )
    else:
        logger.info("Queued %d items for cover enrichment", queued)

_SCAN_LOG_RETENTION_DAYS = 90

_SCAN_LOG_PRUNE_INTERVAL = 3600  # seconds between prune checks

# A household that has not pruned yet starts from this value (-inf: prune on
# its first call); each household's own time lives in the dict (G13).
_scan_log_last_prune: float = float("-inf")
_scan_log_pruned_at: dict[int, float] = {}

def _log_scan(isbn: str, media_type: str, result: str, item_id: int | None = None, mode: str = "add"):
    import time
    with get_db() as db:
        hid = household.scope_id(db)
        db.execute(
            "INSERT INTO scan_log (isbn, media_type, result, item_id, mode, household_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (isbn, media_type, result, item_id, mode, hid),
        )
        now = time.monotonic()
        if now - _scan_log_pruned_at.get(hid, _scan_log_last_prune) >= _SCAN_LOG_PRUNE_INTERVAL:
            _scan_log_pruned_at[hid] = now
            db.execute(
                "DELETE FROM scan_log WHERE created_at < datetime('now', ?) "
                "AND household_id = (SELECT household_id FROM temp._scope)",
                (f"-{_SCAN_LOG_RETENTION_DAYS} days",),
            )


def _also_in(request: Request, **key) -> list[str]:
    """`cross_library.owners` for the scan's key; call outside every `get_db()` block (G112)."""
    return cross_library.owners(getattr(request.state, "user", None), **key)


def with_fill_oob(request: Request, response):
    """A shared route's card, plus its Shelf Fill session's counts and panel.

    Save anyway and a board-game pick file through `/api/items/manual` and
    `/api/board-games/add`. From a Shelf Fill card (the session header set)
    their reply carries the counts and the panel's first page out of band,
    read after the write committed and stamped with the request's sequence,
    as Shelf Fill's own replies do, so the decided entry leaves the panel at
    once (codex B4). Without the header, or once the session is gone, the
    response is returned as it was.
    """
    from app.routers import shelf_fill  # deferred: shelf_fill imports this module
    fill = shelf_fill._fill_context(request)
    context = {"fill_seq": shelf_fill._fill_seq(request), **shelf_fill._session_oob(fill)}
    if not context.get("fill_panel"):
        return response
    oob = request.app.state.templates.TemplateResponse(
        request, "fragments/fill_session_oob.html", context)
    response.body = response.body + oob.body
    response.headers["content-length"] = str(len(response.body))
    return response


def _duplicate_card(request: Request, templates, code: str, log_type: str, existing, promoted: bool, mode: str,
                    *, extra: dict | None = None, **key):
    """The only builder of the duplicate/promoted scan card.

    Call it after the guard's `get_db()` block has closed (G3, G18, G112): it
    opens its own connection to read ownership, so inside the caller's write
    transaction it would read the pre-transaction state. The guard keeps its
    own SELECT and `promote_wishlisted` call. `key` is the guard's own lookup
    key, for the "Also in" line (`_also_in`); no key means no line. `extra` is
    merged into the context last. The context carries `owned` and
    `on_wishlist`, read in ONE statement so both describe one snapshot: two
    reads let a rival commit between them compose a pair the write funnel
    forbids (codex-D1). A row trashed since the guard reads as neither.

    In a Shelf Fill claim, a decision someone else made meanwhile raises
    (`fill_sessions.check_claim`) before the scan is logged.
    """
    status = "promoted" if promoted else "duplicate"
    fill_sessions.check_claim()
    _log_scan(code, log_type, status, existing["id"], mode)
    with get_db() as db:
        row = db.execute(
            f"SELECT i.owned, {lists.WISHLISTED_SQL} AS wishlisted FROM items_live i WHERE i.id = ?",
            (existing["id"],),
        ).fetchone()
    return templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": status, "isbn": code, "title": existing["title"], "item_id": existing["id"],
         "also_in": _also_in(request, **key),
         "owned": bool(row and row["owned"]), "on_wishlist": bool(row and row["wishlisted"]),
         **(extra or {})},
    )


# Values are the funnel's job: `item_write.validate_item_fields` refuses an
# unknown media_type on every insert and update, including CSV and archive
# import. This helper survives for the two boundaries that do provider work
# *before* the insert and must refuse `auto` (a scan-form option, never a
# stored type) before the lookup is paid for — `/api/title-search` and
# `/api/books/add`. Written against `MEDIA_TYPES` membership rather than the
# string "auto", so a tampered form is caught by the same line.
def is_valid_media_type(value: str | None) -> bool:
    return value in MEDIA_TYPES


# Re-exported from `services/title_lookup.py`, which carries the reasoning.
UPC_METADATA_PROVIDERS = title_lookup.UPC_METADATA_PROVIDERS


def _find_upc_row(db, upc_key: str, media_type: str):
    """The media_type-keyed duplicate row, as one patchable call.

    A module-level function rather than inline SQL so a test can make this
    guard *miss* and prove the `sqlite3.IntegrityError` catch below it is
    real. The two are layers over one property, and `G31`'s rule is that a
    redundant guard absorbs a single-layer mutation: with the guard live, a
    rival row committed during the lookup window is always found here, so the
    catch never runs and a pin that only seeds a rival row proves nothing
    about it. Mirrors `items._find_duplicate_item`, which
    `TestIntegrityErrorGuard` patches for exactly this reason.
    """
    return db.execute(
        "SELECT id, title FROM items_live WHERE upc = ? AND media_type = ?",
        (upc_key, media_type),
    ).fetchone()


def _find_barcode_row(db, upc_key: str, media_type: str):
    """The row a scanned barcode is already on, whatever its type: the picked
    type first, then an owned one, then the oldest.

    A music pick takes a music row first, and passes over a row that was
    changed from music to another type: it keeps the barcode, but it is no
    longer the disc. Its `music_releases` row tells, not the release id, which
    `music_catalog.save_release` clears when the disc is filed again.
    """
    rows = db.execute(
        "SELECT id, title, media_type FROM items_live WHERE upc = ? "
        "ORDER BY media_type IS NOT ?, owned = 0, id", (upc_key, media_type)
    ).fetchall()
    if media_type not in MUSIC_MEDIA_TYPES:
        return rows[0] if rows else None
    for row in rows:
        if row["media_type"] in MUSIC_MEDIA_TYPES:
            return row
    for row in rows:
        if not db.execute("SELECT 1 FROM music_releases WHERE item_id = ?", (row["id"],)).fetchone():
            return row
    return None


def _upc_lookup_error(request, templates, upc_norm: str, media_type: str, mode: str, result):
    """The "check connectivity" card for the UPC Item DB product lookup.

    Reached from that phase only, on a `transport_failed` `ProviderResult`:
    `upcitemdb.lookup` records that for `httpx.TimeoutException` and
    `httpx.NetworkError`, folding everything else into `no_match`, so an
    *unresolvable* barcode reaches the manual-add form while an *unreachable
    network* reaches this card. TMDb has no equivalent handler — a handler
    there would be dead code that reads as live (GOTCHAS G47).

    Logged `error` rather than `not_found` so the troubleshooting docs' log
    agrees with the card. Pinned by `TestATransportFailureIsNotAnAbsentBarcode`.
    """
    logger.warning("Network error looking up UPC %s (%s)", upc_norm, result.outcome)
    _log_scan(upc_norm, media_type, "error", mode=mode)
    return templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "error", "isbn": upc_norm, "media_type": media_type,
         "message": i18n.gettext("Metadata lookup failed — check connectivity"), "preview_cover": None},
    )


async def _scan_upc(request: Request, templates, upc_code: str, media_type: str, location_id: int | None, platform: str | None = None, mode: str = "add"):
    """Handle UPC barcode scan — look up via UPC Item DB + TMDb (or IGDB for games)."""
    upc_norm = upc_svc.normalize_barcode(upc_code)
    # upc_norm goes to UPC Item DB / TMDb as scanned; upc_key is the canonical
    # EAN-13 form everything in the database is stored and matched on, so the
    # same disc scanned as UPC-A and as EAN-13 dedupes to one row (#20).
    upc_key = upc_svc.normalize_upc(upc_code)

    # --- Duplicate check, part 1 of 2: the barcode alone, above the network.
    #
    # Keyed on `upc` with **no media_type term** (one exception for a music
    # pick, in `_find_barcode_row`): a barcode already on the
    # shelf short-circuits here at no outbound cost, so neither `rate_limited`
    # nor `transport_failed` (G47) can reach a row already on the shelf. Part
    # 2 (media_type-keyed) runs at the save, once the effective type is known
    # — deduping on the hint up here would match the wrong row. Manual add
    # keeps its own media_type-keyed check (same UPC, two types is its contract).
    #
    # This is the primary promotion site (#125, triage codex-R2) — most
    # existing UPCs are caught here, not at the race guards below — so the
    # write lock and the promote have to live here too (G18): BEGIN IMMEDIATE
    # first, the promote inside the block, `_log_scan` after it (G3).
    promoted = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = _find_barcode_row(db, upc_key, media_type)
        if existing and mode != "wishlist":
            promoted = item_write.promote_wishlisted(db, existing["id"], location_id=location_id)
    if existing:
        return _duplicate_card(request, templates, upc_norm, existing["media_type"], existing, promoted, mode, upc=upc_key)

    # --- Board games ask GameUPC, not UPC Item DB (#167): a Board Game pick
    # always, Auto once board games are set up (see `route_scan`). Below the
    # duplicate check, so a game already on the shelf costs no lookup. A music
    # pick asks MusicBrainz first (#251). Deferred: both routers import this module.
    from app.routers import items_board_games, items_film_scan, items_music_scan
    routed = await items_board_games.route_scan(request, templates, upc_norm, media_type, location_id, mode=mode)
    if routed is not None:
        return routed
    routed = await items_music_scan.route_scan(request, templates, upc_norm, media_type, location_id, mode)
    if routed is not None:
        return routed

    # --- One UPC Item DB lookup, above the game/film fork.
    #
    # Both branches read this same record; each used to fetch it separately,
    # below a fork chosen from the dropdown hint alone. Detection reads the
    # product's raw title and category, so the record has to be in hand before
    # anything decides which provider to ask.
    # An `.outcome` check rather than an `except`: `upcitemdb.lookup` returns
    # `transport_failed` instead of re-raising, so offline still reaches the
    # connectivity card and an unknown barcode still reaches the manual form
    # (G47) — without a handler that reads as live when nothing can raise.
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        product_result = await upcitemdb.lookup(upc_norm, client)
    if scan_outcome.enrich_status(product_result) == "offline":  # a 5xx falls through (#190)
        # A failed MusicBrainz search wins over the connectivity card (#269).
        card = items_music_scan.offline_lookup_card(request, templates, upc_norm=upc_norm,
                                                    media_type=media_type, mode=mode)
        if card is not None:
            return card
        return _upc_lookup_error(request, templates, upc_norm, media_type, mode, product_result)
    product = product_result.payload

    # --- Detection, now that the product record is in hand.
    #
    # This is the fork that used to read the dropdown hint alone. It reads the
    # raw product title and category instead (`G46` — the raw title, never a
    # `search_queries` rung: the ladder strips exactly the markers tier 2
    # matches on). The hint is still an input, but it is now one signal among
    # several rather than an oracle.
    hint = media_type
    barcode_type = upc_svc.detect_barcode_type(upc_norm)
    detection = detect.detect_media_type(
        barcode_type,
        hint,
        (product or {}).get("title"),
        (product or {}).get("category"),
    )
    media_type = detection.media_type
    detect_reason = detection.reason
    detect_overrode = media_type != hint
    routed = await items_music_scan.route_after_lookup(request, templates, upc_norm, hint, detection, product_result, location_id, mode)
    if routed is not None:
        return routed

    # Video games: the record above, then IGDB for metadata.
    if media_type == "video_game":
        return await _scan_upc_game(
            request, templates, upc_norm, product, location_id, platform, mode,
            detect_reason=detect_reason, detect_overrode=detect_overrode,
            product_result=product_result,
        )

    return await items_film_scan.scan_film(
        request, templates, upc_norm=upc_norm, upc_key=upc_key, product=product,
        product_result=product_result, media_type=media_type, detection=detection,
        detect_reason=detect_reason, detect_overrode=detect_overrode,
        location_id=location_id, mode=mode, pick=hint,
    )

async def _first_hit(queries, search):
    """Try each query in turn; return `(ProviderResult, query | None)`.

    `search` is a coroutine answering a `ProviderResult` whose payload, on a
    hit, is a metadata **dict** — the game adapter unwraps its provider's list
    to the *accepted* candidate first, so this never carries a list (G45). The
    film path climbs `upcitemdb.search_queries`' ladder, floor at
    `MIN_SOLO_WORD` (G46); the game path sends `game_queries` × `game_attempts`,
    with no shortened rung.

    The first `found` returns with its query. A `rejected`, `rate_limited` or
    `transport_failed` **stops the ladder** and returns `(that record, None)`:
    the same credential cannot answer differently on a shorter query, and a
    host that just timed out costs another `HTTP_TIMEOUT` per retry. The
    rejection stop is what the raise used to do; the transport stop is a
    deliberate change from today, where `tmdb.lookup_by_title` returned `None`
    on a timeout and the ladder tried the next rung. All rungs missing folds
    to `combine`, so the caller still learns what the ladder as a whole saw.
    """
    results = []
    for query in queries:
        result = await search(query)
        if result.found:
            return result, query
        results.append(result)
        if result.outcome in ("rejected", "rate_limited", "transport_failed"):
            return result, None
    return provider_result.combine(results, provider="ladder"), None


async def _scan_upc_game(request: Request, templates, upc_norm: str, product: dict | None, location_id: int | None, platform: str | None = None, mode: str = "add", detect_reason: str = "", detect_overrode: bool = False, product_result: provider_result.ProviderResult | None = None):
    """Handle UPC scan for video games: the caller's product record → IGDB.

    `product` is the UPC Item DB record `_scan_upc` already fetched. This
    function used to look it up again itself, which cost a second outbound
    call per game scan and — more importantly — put the fetch *below* the
    game/film fork, so nothing could read the product to decide which branch
    to take. It is a parameter now precisely so detection can run above it.

    `product_result` is the caller's own record for that lookup, passed down
    rather than re-derived — a signal produced above a fork has to reach
    *both* branches or one barcode gets two stories. It is read only where the
    ladder never runs: below, the card projects from the IGDB record alone.
    """
    # Step 1: the barcode title's first field, and that field stripped of brand
    # and platform words (#191). Not the film path's shortening ladder.
    title, brand = (product or {}).get("title") or "", (product or {}).get("brand")
    f1, stripped = upcitemdb.game_title_fields(title, brand)
    queries = upcitemdb.game_queries(title, brand)

    if not queries:
        # The film branch's twin: a product-lookup 429 leaves no title, so this
        # returns above the `enrich_status` ladder and is the one place the
        # product record's own failure channel is what the card has to report.
        state = scan_outcome.not_found_status(product_result)
        _log_scan(upc_norm, "video_game", "error" if state == "unavailable" else "not_found", mode=mode)
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "not_found", "isbn": upc_norm, "media_type": "video_game",
             "message": i18n.gettext("Not found — add manually below"), "preview_cover": None,
             "enrich_status": state, "enrich_provider": scan_outcome.provider_label(product_result),
             "locations": _manual_form_locations()},
        )

    # Step 2: Search IGDB for metadata using that title
    with get_db() as db:
        igdb_id = get_setting(db, "igdb_client_id")
        igdb_secret = get_setting(db, "igdb_client_secret")

    metadata = None
    # Seeded, not left unset — the same shape the film branch uses: the ladder
    # below runs only when both credentials are configured.
    igdb_result = provider_result.no_credential("igdb")
    if igdb_id and igdb_secret:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            # The helper unwraps the first candidate whose whole title agrees
            # (G45, G74). `platform` IS forwarded, on purpose (#191, reversing
            # G77's note): filtered only for an IGDB slug, never unfiltered
            # after it — the title guard cannot tell platforms apart.
            igdb_result, _matched = await _first_hit(
                title_lookup.game_attempts(queries, platform),
                lambda a: title_lookup.lookup_by_title(
                    a[0], "video_game", client, platform=a[1],
                    accept=lambda t: title_match.game_title_agrees(t, f1, stripped),
                    creds={"igdb_client_id": igdb_id, "igdb_client_secret": igdb_secret}),
            )
            if igdb_result.outcome == "rejected":
                logger.warning(
                    "IGDB rejected the configured credentials for UPC %s — filing title only",
                    upc_norm,
                )
            if igdb_result.found:
                metadata = igdb_result.payload

    # The same decision the film branch makes, from the same function.
    # `igdb.search_games` used to collapse a rejected Twitch token, a spent
    # quota, a transport failure and an empty result into one `[]`; each is
    # its own outcome now (#42, #49), token-endpoint 429 included. And as on
    # the film branch, `product_result` is deliberately not combined in — it
    # is `found` by construction here too (`queries` comes from the product
    # title), so found-wins would file every IGDB failure as a clean hit.
    # No `has_provider`: a video game always has IGDB.
    enrich_status = scan_outcome.enrich_status(igdb_result)

    # Save item — IGDB metadata if found, else title-only under the barcode's
    # title field (F1: `game_queries` puts it first)
    source = "igdb" if metadata else "upc"
    game_title = metadata["title"] if metadata else queries[0]

    # `G18` — guard-then-write, exactly as on the film branch above: take the
    # write lock before the duplicate query so the check and the insert see one
    # state, and turn a lost race into the duplicate card rather than a 500.
    upc_key = upc_svc.normalize_upc(upc_norm)
    existing = None
    item_id = None
    value_error = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = _find_upc_row(db, upc_key, "video_game")
        if existing is None:
            try:
                item_id = insert_item(
                    db,
                    title=game_title,
                    description=metadata.get("description") if metadata else None,
                    media_type="video_game",
                    publisher=metadata.get("publisher") if metadata else None,
                    publish_year=metadata.get("publish_year") if metadata else None,
                    series_name=metadata.get("series_name") if metadata else None,
                    platform=platform,
                    location_id=location_id,
                    upc=upc_key,
                    source=source,
                    owned=0 if mode == "wishlist" else 1,
                    wishlisted=(mode == "wishlist"),
                )
            except ItemValueError as e:  # unknown platform or stale location (#54)
                value_error = str(e)
            except sqlite3.IntegrityError:
                existing = _find_upc_row(db, upc_key, "video_game")
                if existing is None:
                    raise
        promoted = bool(existing) and mode != "wishlist" and item_write.promote_wishlisted(db, existing["id"], location_id=location_id)

    # Outside the write transaction — _log_scan opens its own connection.
    if value_error:
        _log_scan(upc_norm, "video_game", "error", None, mode)
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": upc_norm, "message": value_error},
        )
    if existing:
        return _duplicate_card(request, templates, upc_norm, "video_game", existing, promoted, mode, upc=upc_key)

    # Download cover — skipped on a restored row that already has one, the
    # same rule as the film branch above.
    cover_path = None
    cover_url = metadata.get("cover_url") if metadata else None
    if cover_url and not restore_report.keeps_stored_cover(item_id):
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            cover_path = await covers._download_to_item(item_id, cover_url, client)
        if cover_path:
            with get_db() as db:
                covers.set_item_cover(db, item_id, cover_path, touch=False)

    status = restore_report.restored_status(item_id, "wishlisted" if mode == "wishlist" else "added")
    _log_scan(upc_norm, "video_game", status, item_id, mode)

    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {
            "status": status, "isbn": upc_norm,
            **({"title": game_title,
                "authors": metadata.get("developer") if metadata else None,
                "cover_path": cover_path}
               if status != "restored" else restore_report.restored_card(item_id)),
            "item_id": item_id,
            "source": source, "media_type_label": i18n.gettext("Video Game"), "media_type": "video_game",
            # T5 renders these; T4 only has to carry them.
            "detect_reason": detect_reason, "detect_overrode": detect_overrode,
            "enrich_status": enrich_status, "enrich_provider": "IGDB",
            "also_in": _also_in(request, upc=upc_key),
        },
    )
    return resp


def _manual_form_locations():
    """Shelf options for the manual-add form's location picker (#19).

    Only the scan_result.html branches that render the manual entry form
    (status == 'not_found') need this — every other render of that fragment
    shows a status card with no form.
    """
    with get_db() as db:
        return db.execute("SELECT id, name FROM locations_live ORDER BY sort_order, name").fetchall()


def bulk_set_disc_format(item_ids: list[int], fields: dict) -> dict:
    """Set (or clear) the disc format on the films in a selection.

    Only `dvd` items are written; the rest of the selection is left alone and
    `updated` counts the films. It takes no other field, so "which rows did
    this touch" has one answer.
    """
    if len(fields) != 1:
        return {"ok": False, "message": i18n.gettext("Set the disc format on its own, not with another field.")}
    value = fields["disc_format"]
    if value in ("", None, "__clear__"):
        value = None
    marks = ",".join("?" for _ in item_ids)
    with get_db() as db:
        # The film list is read under the write lock, so a row trashed or
        # retyped while we waited is not written (G18).
        db.execute("BEGIN IMMEDIATE")
        films = [
            r["id"] for r in db.execute(
                f"SELECT id FROM items_live WHERE media_type = 'dvd' AND id IN ({marks})", item_ids
            ).fetchall()
        ]
        if not films:
            return {"ok": False, "message": i18n.gettext(
                "None of the selected items is a DVD or Blu-ray, so no disc format was set.")}
        try:
            updated = update_items_fields(db, films, {"disc_format": value})
        except ItemValueError as e:
            return {"ok": False, "message": str(e)}
    return {"ok": True, "updated": updated}


def with_focus(response, element_id: str | None):
    """Name the element that takes the keyboard focus once the answer is on the
    page, because the swap removes the control that was pressed. `app.js` moves
    it, and only when nothing else has the focus. After settle, not after swap:
    htmx binds the new controls in between (G189)."""
    if element_id:
        response.headers["HX-Trigger-After-Settle"] = json.dumps(
            {"shelfFocus": {"target": "body", "id": element_id}})
    return response
