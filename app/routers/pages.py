from datetime import date, datetime, timedelta
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.row_ids import RowId, SQLITE_INT_MIN, StoredInt
from app import browse_filters, features, i18n, nav, numbers, start_page, version
from app.auth import require_role, require_server_admin, require_settings_access
from app.features import require_feature
from app.i18n import N_
from app.config import (
    MEDIA_TYPES, DEFAULT_PAGE_SIZE, MAX_PAGE, BOOK_MEDIA_TYPES, MUSIC_MEDIA_TYPES, STATUS_MEDIA_TYPES,
    status_labels, FINISHED_LABELS,
    MAX_INGEST_LONG_EDGE, MIN_INGEST_LONG_EDGE,
)
from app.services.synopsis import SYNOPSIS_MEDIA_TYPES
from app.currency import get_currency
from app.services import author_index
from app.services import borrow_requests as borrow_requests_svc
from app.services import borrowings
from app.services import card_credits
from app.services import collection_value
from app.services import browse_counts
from app.services import browse_query
from app.services import cross_library
from app.services import editions
from app.services import finishes
from app.services import lists
from app.services import membership
from app.services import finish_together, reading
from app.services import reading_goals
from app.services import saved_searches
from app.services import isbn as isbn_svc
from app.services import national
from app.services import upc as upc_svc
from app.services import update_check
from app.services import up_next
from app.services import user_settings
from app.services import tags as tags_svc
from app.services import periodical_records, price_alerts
from app.services import tiling
from app.services import buy_links as buy_links_svc
from app.services import custom_links as custom_links_svc
from app.services import price_links as price_links_svc
from app.services import release_radar
from app.services import series_completeness, series_defaults, series_list
from app.services import local_day, wrapups
from app.services.rating import stars_text as rating_stars_text
from app.database import get_db, get_setting, get_game_platforms
from app.routers import journal as journal_routes
from app.routers import periodicals, related_media
from app.services import copy_departures, copy_labels, item_contents, item_copies, item_template, item_write
from app.services import locations as location_svc
from app.services.home_dashboard import dashboard_summary

router = APIRouter()


@router.get(start_page.PATH)
async def start(user=Depends(require_role("viewer"))):
    """The address the installed app opens: 303 to the person's chosen page.

    Reads the stored name and never writes it, so a launch changes nothing.
    The path carries no base path; the header stage adds it.
    """
    with get_db() as db:
        stored = user_settings.get(db, user["id"], start_page.SETTING_KEY)
    name = start_page.resolve(user, stored)
    return RedirectResponse(
        start_page.path_of(name), status_code=303, headers={"Cache-Control": "no-store"}
    )


@router.get("/")
async def index(
    request: Request,
    user=Depends(require_role("viewer")),
):
    """Render a collection overview while leaving Browse for exploration."""
    # A newer Shelf is news for server admins, and not while they read as someone.
    build = None
    if user["is_server_admin"] and request.state.reading_as is None:
        build = version.current()  # may log, so before the connection opens
    update_notice = None
    with get_db() as db:
        # One read snapshot (G228): an item started or paused between the reads
        # must not show in both In progress and Up next.
        db.execute("BEGIN")
        summary = dashboard_summary(db, recent_limit=24)
        reading_goal = None
        if features.feature_enabled("stats"):
            card = reading_goals.card(db, _today().year)
            reading_goal = card if card["goal"] else None
        if build is not None:
            update_notice = update_check.home_notice(db, user["id"], build)

    return request.app.state.templates.TemplateResponse(
        request,
        "home.html",
        {
            **summary,
            "update_notice": update_notice,
            "reading_goal": reading_goal,
            "media_type_labels": MEDIA_TYPES,
        },
    )


@router.get("/browse")
async def browse(
    request: Request,
    _=Depends(require_role("viewer")),
):
    """The Collection page — first paint of the item grid and its filters.

    Filter values are read from the query string via the registry rather than
    declared as parameters here, exactly as `/api/search` does: a filter added
    to `app/browse_filters.py` needs no change in this signature. The dropdown
    counts come from the same `browse_counts.filter_counts` helper `/api/search`
    uses, so the first paint and the first OOB swap cannot disagree.
    """
    values = browse_query.read_browse_values(request.query_params)
    type_error = browse_filters.type_selection_error(values)
    if type_error:
        message = i18n.gettext(type_error)
        return HTMLResponse(message, status_code=422, headers={
            "HX-Trigger": json.dumps({"showToast": {"message": message, "type": "error"}}),
        })

    with get_db() as db:
        # One snapshot for the count, the rows and the menus (G228).
        db.execute("BEGIN")
        # DEFAULT_PAGE_SIZE is this module's attribute, read at call time —
        # the parity tests patch it here.
        result = browse_query.page(db, values, page=1, per_page=DEFAULT_PAGE_SIZE)
        items, tags_by_item = result.rows, result.tags_by_item
        credits_by_item = card_credits.for_items(db, items)
        content_matches = item_contents.matches(db, [i["id"] for i in items], values["q"])
        total_filtered = result.total

        series_names = [
            row["series_name"]
            for row in db.execute(
                "SELECT DISTINCT series_name FROM items_live "
                "WHERE series_name IS NOT NULL AND TRIM(series_name) != '' "
                "ORDER BY series_name COLLATE NOCASE"
            ).fetchall()
        ]

        # Cross-filter dropdown counts — `locations`, `type_counts`,
        # `location_counts`, `reading_status_counts`, `owned_count`,
        # `wishlist_count` and `filtered_total` all come from here.
        counts = browse_counts.filter_counts(db, values, total_filtered)

        # Deliberately still global (design §5): none of these appears in
        # `fragments/filter_counts_oob.html`, so none can diverge.
        lent_out_count = db.execute(
            "SELECT COUNT(DISTINCT c.item_id) as c FROM checkouts_live c "
            "JOIN items_live i ON i.id = c.item_id WHERE c.checked_in IS NULL"
        ).fetchone()["c"]

        from app.services.tags import get_all_tags
        all_tags = get_all_tags(db)

        # Languages present in the library — the filter only renders/offers
        # what actually exists, one option per language whatever code is stored.
        item_languages = sorted(
            {
                national.book_lang_key(row["language"])
                for row in db.execute(
                    "SELECT DISTINCT language FROM items_live "
                    "WHERE language IS NOT NULL AND language != ''"
                ).fetchall()
            },
            key=lambda code: (national.book_lang_name(code).casefold(), code),
        )

        has_more = len(items) < total_filtered

        # The author filter's chip shows a name, not an id (#117b).
        author_filter_label = (
            author_index.name_for(db, values["author_filter"])
            if values["author_filter"] else None
        )
        author_filter_gone = bool(values["author_filter"]) and author_filter_label is None
        if author_filter_gone:
            author_filter_label = i18n.gettext("Author no longer exists")

        # The tag column compares without case, so the stored spelling is found
        # in SQL; Python's lower() folds more than SQLite does. A tag nothing
        # carries keeps its own value, so the control still shows the filter.
        active_tag = values["tag"]
        tag_missing = False
        if active_tag:
            stored = db.execute(
                "SELECT name FROM tags_live WHERE name = ?", (active_tag,)
            ).fetchone()
            if stored:
                active_tag = stored["name"]
            else:
                tag_missing = True

        # The bulk bar suggests them. A viewer has no bar.
        editor = request.state.user.get("role") in ("admin", "editor")
        lenders = borrowings.lenders(db) if editor else []

        load_more_url = browse_query.load_more_url(values, 2)

        saved_panel = saved_searches.panel(db)
        search_links = custom_links_svc.for_search(db, values["q"])

    ctx = {
        "items": items,
        "card_credits": credits_by_item,
        "content_matches": content_matches,
        "tags_by_item": tags_by_item,
        "media_types": MEDIA_TYPES,
        "series_names": series_names,
        "all_tags": all_tags,
        "lent_out_count": lent_out_count,
        "lenders": lenders,
        "item_languages": item_languages,
        "has_more": has_more,
        "has_filters": browse_filters.has_active_filters(values),
        "load_more_url": load_more_url,
        "seven_days_ago": (datetime.now(tz=None) - timedelta(days=7)).strftime("%Y-%m-%d"),
        "initial_query": values["q"],
        "author_filter_label": author_filter_label,
        "author_filter_gone": author_filter_gone,
        "active_tag": active_tag,
        "tag_missing": tag_missing,
        "saved_panel": saved_panel,
        "search_links": search_links,
        "search_text": values["q"].strip(),
        "initial_filters": {name: values[name] for name in browse_filters.FILTER_NAMES},
    }
    ctx.update(cross_library.browse_context(request.state.user, request.query_params, values["q"]))
    # `render_oob_counts` is deliberately NOT set: `browse.html` includes
    # `fragments/filter_counts_oob.html` via the item grid, and setting it
    # would emit a second copy of every filter `<select>` into this page.
    ctx.update(counts)

    return request.app.state.templates.TemplateResponse(
        request,
        "browse.html",
        ctx,
    )


@router.get("/discover")
async def discover(request: Request, _=Depends(require_role("viewer")),
                   __=Depends(require_feature("hardcover"))):
    with get_db() as db:
        has_hardcover = bool(get_setting(db, "hardcover_token"))
    return request.app.state.templates.TemplateResponse(
        request, "discover.html", {"has_hardcover": has_hardcover},
    )


@router.get("/scan")
async def scan(
    request: Request,
    add: str = "",
    from_: str = Query("", alias="from"),
    mode: str = "",
    code: str = "",
    location: str = "",
    _=Depends(require_role("editor")),
):
    """The scan surface. `?add=manual` opens the manual entry panel (#120),
    and `?from={id}` prefills it from an existing item.

    `from` is typed `str` and parsed here rather than annotated `int | None`.
    FastAPI validates an annotation *before* the handler runs, so a typed int
    would return 422 on `?from=notanumber` and the panel could never degrade
    gracefully. `item_detail` below uses the same tolerant idiom. Missing,
    malformed, zero, negative and nonexistent ids all mean the same thing: no
    prefill, a normal 200 page. Never a 404.
    """
    candidate = numbers.whole(from_, 1) or 0

    # An audit report's Add link seeds Add mode and the code. Honoured only
    # as a pair: mode exactly "add" and a code of at most 64 characters.
    seed_mode, seed_code = ("add", code) if mode == "add" and len(code) <= 64 else ("", "")

    with get_db() as db:
        locations = db.execute(
            "SELECT * FROM locations_live ORDER BY sort_order, name"
        ).fetchall()
        game_platforms = get_game_platforms(db)
        # A location page's Audit link seeds Inventory mode and the location,
        # also only as a pair. It starts no audit.
        seed_location = location_svc.seed_location(locations, location) if mode == "inventory" else ""
        if seed_location:
            seed_mode = "inventory"
        borrowers = db.execute(
            "SELECT * FROM borrowers_live ORDER BY name"
        ).fetchall()
        # The same field set the copy-template endpoint serves the in-form
        # picker, read through the one helper both share.
        #
        # NULL columns are normalized to "" here rather than in the helper:
        # the endpoint serves JSON, where `null` is the honest answer and the
        # picker's JS skips it (`applyTemplate`). A template has no such
        # guard — Jinja renders None as the text "None", which reached the
        # Series and Publisher inputs and made the Year input unparseable.
        manual_prefill = {
            name: ("" if value is None else value)
            for name, value in (
                (item_template.copyable_fields(db, candidate) if candidate > 0 else None)
                or {}
            ).items()
        }
        # The other form of the panel, for the type Magazine (#312).
        issue_form = (periodicals.issue_form(db, like=candidate)
                      if features.feature_enabled("periodicals") else {})
        copy_prefix = copy_labels.prefix(db)
    return request.app.state.templates.TemplateResponse(
        request,
        "scan.html",
        {"copy_prefix": copy_prefix,
         "media_types": MEDIA_TYPES, "game_platforms": game_platforms,
         "locations": locations, "borrowers": borrowers,
         "manual_open": add == "manual", "manual_prefill": manual_prefill,
         "off_scan_modes": features.disabled_scan_modes(),
         "seed_mode": seed_mode, "seed_code": seed_code, "seed_location": seed_location,
         "status_label_sets": _status_label_sets(), **issue_form},
    )


def _status_label_sets():
    """The Scan card's default-status options per media type, as ordered
    `[value, word]` pairs in `READING_STATUSES` order: `auto` gets the neutral
    set, and every status-capable type its own. The keys other than `auto`
    are the types the control is enabled for."""
    def pairs(labels):
        return [[value, i18n.gettext(word)] for value, word in labels.options()]
    sets = {t: pairs(status_labels(t)) for t in sorted(STATUS_MEDIA_TYPES)}
    return {"auto": pairs(status_labels(None)), **sets}


@router.get("/intake")
async def intake(request: Request, _=Depends(require_role("editor")),
                 __=Depends(require_feature("intake"))):
    """Shelf-photo bulk intake page."""
    from app.database import get_all_settings
    with get_db() as db:
        locations = db.execute(
            "SELECT * FROM locations_live ORDER BY sort_order, name"
        ).fetchall()
        app_settings = get_all_settings(db)
    provider = app_settings.get("vision_provider") or ""
    return request.app.state.templates.TemplateResponse(
        request,
        "intake.html",
        {"locations": locations, "vision_provider": provider,
         "media_types": MEDIA_TYPES},
    )


@router.get("/item/{item_id}")
async def item_detail(
    request: Request,
    item_id: RowId,
    from_: str = Query("", alias="from"),
    borrow: str = Query(""),
    user=Depends(require_role("viewer")),
):
    from_borrow = borrow
    back = nav.back_target(from_)
    with get_db() as db:
        # One read snapshot (G228): the status section and the Up Next control
        # must not describe two different moments.
        db.execute("BEGIN")
        item = db.execute(
            f"SELECT i.*, l.name as location_name, "
            f"{lists.WISHLISTED_SQL} AS wishlisted "
            "FROM items_live i "
            "LEFT JOIN locations_live l ON i.location_id = l.id "
            "WHERE i.id = ?",
            (item_id,),
        ).fetchone()
        if not item:
            return RedirectResponse(url="/browse")

        # Checkout info
        current_checkout = db.execute(
            "SELECT c.*, b.name as borrower_name FROM checkouts_live c "
            "JOIN borrowers_live b ON c.borrower_id = b.id "
            "WHERE c.item_id = ? AND c.checked_in IS NULL",
            (item_id,),
        ).fetchone()
        checkout_history = db.execute(
            "SELECT c.*, b.name as borrower_name FROM checkouts_live c "
            "JOIN borrowers_live b ON c.borrower_id = b.id "
            "WHERE c.item_id = ? ORDER BY c.created_at DESC LIMIT 10",
            (item_id,),
        ).fetchall()
        borrowers = db.execute("SELECT * FROM borrowers_live ORDER BY name").fetchall()
        borrowing = borrowings.open_loan(db, item_id)
        past_borrowings = borrowings.history(db, item_id)

        # Borrow requests (Lending on only). A viewer may ask for an owned item
        # that is not out; an owner or member sees how many asks wait.
        can_request_borrow = False
        own_borrow_request = None
        item_pending_requests = 0
        if features.feature_enabled("lending"):
            if user["role"] == "viewer":
                own_borrow_request = borrow_requests_svc.own_request_for_item(
                    db, user["id"], item_id)
                can_request_borrow = bool(item["owned"]) and not current_checkout
            elif user["role"] in ("admin", "editor"):
                item_pending_requests = borrow_requests_svc.pending_count_for_item(db, item_id)
        borrow_notice = (
            from_borrow if from_borrow in (borrow_requests_svc.REQUESTED,
                                           borrow_requests_svc.UNAVAILABLE) else None
        )

        edition_block = editions.block(db, item_id)
        related_items = related_media.related_items(db, item_id)

        # This item's own playback link.
        abs_url = None
        abs_url_val = get_setting(db, "abs_url")
        if abs_url_val and item["abs_id"]:
            from app.services.audiobookshelf import get_playback_url
            abs_url = get_playback_url(abs_url_val, item["abs_id"], get_setting(db, "abs_public_url"))

        kavita_url = None
        if features.feature_enabled("kavita"):
            from app.services import kavita_sync
            kavita_url = kavita_sync.item_urls(db, [item_id]).get(item_id)

        # The push button needs the caller's own effective token (D14), not
        # the instance one: push runs on the caller's Hardcover account. None
        # while reading as, which the push refuses (T8).
        has_personal_hardcover = (getattr(request.state, "reading_as", None) is None
                                  and bool(user_settings.effective_hardcover_token(db, user["id"])))

        game_platforms = get_game_platforms(db)

        # Every physical copy, not just the primary. `items.location_id` is
        # the compatibility seam and names only one place; a merged item can
        # legitimately have copies in two (issue #116).
        copies = item_copies.copies_for_item(db, item_id)
        departures = copy_departures.block_context(
            db, item, editor=user["role"] in ("admin", "editor"))
        # The copies block's controls build their location <select> from this;
        # a fragment re-rendered without it loses every picker. There is no
        # shared all_locations() helper — four routes inline this same query.
        locations = db.execute(
            "SELECT * FROM locations_live ORDER BY sort_order, name"
        ).fetchall()

        from app.services.tags import get_item_tags, get_all_tags
        item_tags = get_item_tags(db, item_id)
        all_tags = get_all_tags(db, media_type=item["media_type"])

        reading_history = reading.history(db, item_id)
        finish_panel = finish_together.panel(db, item)
        # The journal timeline, only while its feature is on (part 3b).
        journal_ctx = (journal_routes.context(db, item)
                       if features.feature_enabled("journal") else {"journal": None})

        up_next_control = up_next.control(db, item)
        finished_by = membership.finished_by(db, item_id)

        item_authors = author_index.authors_for(db, item_id)

        # Series progress from two labelled sources: local siblings and the
        # Hardcover series_meta row. Never blended into one number — see
        # .devdocs plan §4. NOCASE identity, matching /api/series/check, the
        # series_meta key, and (since this branch) /series's own grouping.
        series_progress = None
        if item["series_name"] and item["series_name"].strip():
            siblings = db.execute(
                "SELECT owned, series_position, series_label FROM items_live "
                "WHERE series_name = ? COLLATE NOCASE",
                (item["series_name"],),
            ).fetchall()
            # Volumes, not rows: an omnibus holds several, and two editions of
            # one volume are one.
            volumes = series_list.held_volumes(siblings)
            whole = {int(n) for n in volumes if n.is_integer() and n >= 1}
            owned = whole.intersection(series_list.held_volumes(r for r in siblings if r["owned"]))
            meta = db.execute(
                "SELECT hc_total, hc_books FROM series_meta_live "
                "WHERE name = ? COLLATE NOCASE",
                (item["series_name"],),
            ).fetchone()
            # A malformed stored list reads as never checked, as on /series
            # (#273); a NULL one is a pre-0.113.0 check and keeps its count.
            if meta and meta["hc_books"] is not None \
                    and series_completeness.parse_stored_books(meta["hc_books"]) is None:
                meta = None
            series_progress = {
                "count": max(len(siblings), len(volumes)),
                "owned": len(owned),
                "top": max(whole) if whole else None,
                "gaps": series_list.find_gaps(volumes),
                "hc_total": meta["hc_total"] if meta else None,
            }
        # The list-price line reads history only for the live item on screen;
        # the template also gates it on feature_on('price_alerts').
        price_line = price_alerts.price_line(db, item_id) if item["wishlisted"] else None
        buy_links = buy_links_svc.for_item(db, item) if item["wishlisted"] else []
        custom_links = custom_links_svc.for_item(db, item, item_authors)
        periodical_issue = (periodical_records.issue_of(db, item_id)
                            if features.feature_enabled("periodicals") else None)
        contents = item_contents.of_item(db, item_id)

    return request.app.state.templates.TemplateResponse(
        request,
        "item_detail.html",
        {
            "item": item,
            "item_id": item_id,
            "contents": contents,
            "contents_offered": item_contents.offered(item["media_type"], contents),
            "back": back,
            "copies": copies,
            **departures,
            "locations": locations,
            "item_tags": item_tags,
            "all_tags": all_tags,
            "media_types": MEDIA_TYPES,
            "book_media_types": BOOK_MEDIA_TYPES,
            "music_media_types": MUSIC_MEDIA_TYPES,
            "status_media_types": STATUS_MEDIA_TYPES,
            "synopsis_media_types": SYNOPSIS_MEDIA_TYPES,
            "game_platforms": game_platforms,
            "has_personal_hardcover": has_personal_hardcover,
            "current_checkout": current_checkout,
            "checkout_history": checkout_history,
            "borrowing": borrowing,
            "past_borrowings": past_borrowings,
            "borrowers": borrowers,
            "can_request_borrow": can_request_borrow,
            "own_borrow_request": own_borrow_request,
            "item_pending_requests": item_pending_requests,
            "borrow_notice": borrow_notice,
            "now_date": date.today().isoformat(),
            **edition_block,
            "related_items": related_items,
            "abs_url": abs_url,
            "kavita_url": kavita_url,
            "reading_history": reading_history,
            "finish_panel": finish_panel,
            **journal_ctx,
            "up_next": up_next_control,
            "finished_by": finished_by,
            "series_progress": series_progress,
            "item_authors": item_authors,
            "price_line": price_line,
            "buy_links": buy_links,
            "custom_links": custom_links,
            "periodical_issue": periodical_issue,
        },
    )


@router.get("/item/{item_id}/edit")
async def item_edit(
    request: Request,
    item_id: RowId,
    from_: str = Query("", alias="from"),
    error: str | None = Query(None),
    trashed: StoredInt | None = Query(None),
    _=Depends(require_role("editor")),
):
    back = nav.back_target(from_)
    trashed_title = None
    with get_db() as db:
        item = db.execute(
            f"SELECT i.*, {lists.WISHLISTED_SQL} AS wishlisted FROM items_live i WHERE i.id = ?",
            (item_id,),
        ).fetchone()
        if not item:
            return RedirectResponse(url="/browse")
        # An identifier_in_trash refusal names the blocking row by id; the
        # title is resolved here and escaped by the template, so nothing the
        # user typed is ever echoed back through the query string (G58).
        # FastAPI rejects a non-integer `trashed`, so no parsing is needed.
        if trashed is not None:
            trashed_title = item_write.trashed_title(db, trashed)
        locations = db.execute(
            "SELECT * FROM locations_live ORDER BY sort_order, name"
        ).fetchall()
        game_platforms = get_game_platforms(db)
        item_tags = tags_svc.get_item_tags(db, item_id)
        all_tags = tags_svc.get_all_tags(db, media_type=item["media_type"])
        borrowing = borrowings.open_loan(db, item_id)
        newest_borrowing_id = borrowings.newest_id(db, item_id)
        lenders = borrowings.lenders(db)
    # #87 T2: the edit funnel now saves a legacy checksum-invalid isbn/upc
    # unchanged rather than bouncing every save on that row (T1). Surface
    # that silently-kept state to the editor instead of leaving it invisible.
    isbn_invalid = bool(item["isbn"]) and isbn_svc.canonical_isbn_pair(item["isbn"]) is None
    upc_invalid = bool(item["upc"]) and not upc_svc.canonical_retail_barcode(item["upc"])[0]
    return request.app.state.templates.TemplateResponse(
        request,
        "item_edit.html",
        {"item": item, "back": back, "media_types": MEDIA_TYPES, "game_platforms": game_platforms,
         "locations": locations, "error": error, "borrowing": borrowing, "lenders": lenders,
         "newest_borrowing_id": newest_borrowing_id,
         "trashed_title": trashed_title,
         "item_id": item_id, "item_tags": item_tags, "all_tags": all_tags,
         "isbn_invalid": isbn_invalid, "upc_invalid": upc_invalid},
    )


def _today() -> date:
    """The date the Stats pages read — one seam, so a test can pin January."""
    return date.today()


def _month_abbr(month: int) -> str:
    """Short month name for a chart label, translated at request time (G154)."""
    names = (
        i18n.pgettext("month abbreviation", "Jan"),
        i18n.pgettext("month abbreviation", "Feb"),
        i18n.pgettext("month abbreviation", "Mar"),
        i18n.pgettext("month abbreviation", "Apr"),
        i18n.pgettext("month abbreviation", "May"),
        i18n.pgettext("month abbreviation", "Jun"),
        i18n.pgettext("month abbreviation", "Jul"),
        i18n.pgettext("month abbreviation", "Aug"),
        i18n.pgettext("month abbreviation", "Sep"),
        i18n.pgettext("month abbreviation", "Oct"),
        i18n.pgettext("month abbreviation", "Nov"),
        i18n.pgettext("month abbreviation", "Dec"),
    )
    return names[month - 1]


def _last_12_month_keys(today: date) -> list[str]:
    """The 12 `YYYY-MM` keys ending with today's month, oldest first."""
    keys = []
    for back in range(11, -1, -1):
        total = today.year * 12 + (today.month - 1) - back
        keys.append(f"{total // 12:04d}-{total % 12 + 1:02d}")
    return keys


@router.get("/stats")
async def stats(request: Request, _=Depends(require_role("viewer")),
                __=Depends(require_feature("stats"))):
    today = _today()
    current_year = str(today.year)
    month_keys = _last_12_month_keys(today)
    with get_db() as db:
        # One read snapshot, so every count on the page describes the same
        # moment. A deferred BEGIN takes no write lock.
        db.execute("BEGIN")
        by_type = db.execute(
            "SELECT media_type, COUNT(*) as c FROM items_live GROUP BY media_type ORDER BY c DESC"
        ).fetchall()
        by_location = db.execute(
            "SELECT l.name as name, COUNT(*) as c "
            "FROM items_live i LEFT JOIN locations_live l ON i.location_id = l.id "
            "GROUP BY l.name ORDER BY c DESC"
        ).fetchall()
        total = db.execute("SELECT COUNT(*) as c FROM items_live").fetchone()["c"]
        stats_wishlist = db.execute(
            f"SELECT COUNT(*) as c FROM items_live i WHERE {lists.WISHLISTED_SQL}"
        ).fetchone()["c"]
        stats_owned = db.execute(
            "SELECT COUNT(*) as c FROM items_live WHERE owned = 1"
        ).fetchone()["c"]
        with_covers = db.execute(
            "SELECT COUNT(*) as c FROM items_live WHERE cover_path IS NOT NULL"
        ).fetchone()["c"]
        without_isbn = db.execute(
            "SELECT COUNT(*) as c FROM items_live WHERE isbn IS NULL"
        ).fetchone()["c"]
        recent = db.execute(
            "SELECT i.*, l.name as location_name FROM items_live i "
            "LEFT JOIN locations_live l ON i.location_id = l.id "
            "WHERE i.created_at >= datetime('now', '-30 days') "
            "ORDER BY i.created_at DESC LIMIT 20"
        ).fetchall()

        # --- Dashboard chart data (see .devdocs/archive/completed/STATS_DASHBOARD.md) ---
        read_by_year = finishes.by_year(db)
        read_by_month = finishes.books_by_month(db, month_keys[0], month_keys[-1])
        reading_goal = reading_goals.card(db, today.year)
        rating_rows = db.execute(
            "SELECT rating, COUNT(*) AS c FROM items_live WHERE rating IS NOT NULL GROUP BY rating"
        ).fetchall()
        growth_rows = db.execute(
            f"SELECT substr({local_day.local_stamp('created_at')}, 1, 7) as m, COUNT(*) as c FROM items_live "
            "GROUP BY m ORDER BY m"
        ).fetchall()
        author_rows = db.execute(
            "SELECT authors, COUNT(*) as c FROM items_live "
            "WHERE authors IS NOT NULL AND TRIM(authors) != '' GROUP BY authors"
        ).fetchall()
        valuation_rows = db.execute(
            "SELECT substr(created_at, 1, 10) as d, total_value FROM valuation_history_live "
            "WHERE typeof(total_value) != 'text' ORDER BY created_at"
        ).fetchall()
        # The valuation concerns what you own (#125) — owned = 1.
        current_value = collection_value.owned_total(db)

    by_key: dict[str, dict[str, int]] = {}
    book_by_year: dict[str, int] = {}
    for r in read_by_year:
        key = status_labels(r["media_type"]).key
        by_key.setdefault(key, {})
        by_key[key][r["y"]] = by_key[key].get(r["y"], 0) + r["c"]
        if r["media_type"] in BOOK_MEDIA_TYPES:
            book_by_year[r["y"]] = book_by_year.get(r["y"], 0) + r["c"]

    read_pairs = sorted(book_by_year.items())
    finished_this_year = [
        (by_key.get(labels.key, {}).get(current_year, 0), i18n.gettext(labels.done_lower))
        for labels in FINISHED_LABELS
    ]
    finished_this_year = [(n, word) for n, word in finished_this_year if n > 0]

    # Zero-filled from the 12 keys, so a month with nothing finished keeps its
    # column; a partial date ("2025") passes the BETWEEN but matches no key, so
    # it is in neither the bars nor the figures.
    read_month_pairs = [(_month_abbr(int(k[5:])), read_by_month.get(k, 0)) for k in month_keys]
    read_month_count = sum(v for _, v in read_month_pairs)
    read_month_avg = round(read_month_count / 12, 1)

    running = 0
    growth_pairs = []
    for r in growth_rows:
        running += r["c"]
        growth_pairs.append((r["m"], running))

    # Aggregate by first author (the authors column is a comma-joined string)
    author_counts: dict[str, int] = {}
    for r in author_rows:
        first = r["authors"].split(",")[0].strip()
        if first:
            author_counts[first] = author_counts.get(first, 0) + r["c"]
    top_authors = sorted(author_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]

    valuation_pairs = [(r["d"], r["total_value"]) for r in valuation_rows]

    from app.services import charts
    chart_read = charts.column_chart(
        read_pairs,
        empty_message=i18n.gettext("Mark books as read (with a finish date) to build this chart"),
        name=i18n.gettext("Books Read per Year"))
    # Fixed labels from `stars_text` and counts: no user text reaches the SVG (G58).
    rating_counts = {r["rating"]: r["c"] for r in rating_rows}
    rating_pairs = [(rating_stars_text(n), rating_counts.get(n, 0)) for n in range(1, 11)]
    chart_rating = charts.column_chart(
        rating_pairs, empty_message=i18n.gettext("Rate items to build this chart"),
        name=i18n.gettext("Your Ratings"))
    chart_growth = charts.area_chart(growth_pairs, whole=True, empty_message=i18n.gettext("No items yet"),
                                     name=i18n.gettext("Collection Growth"))
    chart_authors = charts.hbar_chart(top_authors, empty_message=i18n.gettext("No authors yet"),
                                       name=i18n.gettext("Top Authors"))
    currency = get_currency()
    if currency.suffix:
        chart_value_prefix, chart_value_suffix = "", " " + currency.symbol
    else:
        chart_value_prefix, chart_value_suffix = currency.symbol, ""
    chart_valuation = (
        charts.area_chart(valuation_pairs, value_prefix=chart_value_prefix, value_suffix=chart_value_suffix,
                          empty_message=i18n.gettext("Run a batch valuation to start tracking value over time"),
                          name=i18n.gettext("Collection Value Over Time"))
        if len(valuation_pairs) >= 2 else None
    )

    chart_read_month = charts.column_chart(
        read_month_pairs,
        empty_message=i18n.gettext("No books finished in the last 12 months"),
        name=i18n.gettext("Books Read per Month"),
    )

    return request.app.state.templates.TemplateResponse(
        request,
        "stats.html",
        {
            "by_type": by_type,
            "by_location": by_location,
            "total": total,
            "owned_count": stats_owned,
            "wishlist_count": stats_wishlist,
            "with_covers": with_covers,
            "without_isbn": without_isbn,
            "recent": recent,
            "media_types": MEDIA_TYPES,
            "finished_this_year": finished_this_year,
            "current_year": current_year,
            "reading_goal": reading_goal,
            "current_value": current_value,
            "chart_read": chart_read,
            "chart_read_month": chart_read_month,
            "read_month_count": read_month_count,
            "read_month_avg": read_month_avg,
            "chart_rating": chart_rating,
            "chart_growth": chart_growth,
            "chart_authors": chart_authors,
            "chart_valuation": chart_valuation,
            # January only: the previous year's wrap-up, as "<year> in Books".
            "year_in_books": str(today.year - 1) if today.month == 1 else None,
        },
    )


@router.get("/stats/wrapup")
async def stats_wrapup(request: Request, period: str | None = None,
                       _=Depends(require_role("viewer")),
                       __=Depends(require_feature("stats"))):
    today = _today()
    # Asked before the block: it may open a connection of its own (G112).
    with_journal = features.feature_enabled("journal")
    with get_db() as db:
        # One read snapshot, as on Stats: the counts, the tiles and the closer
        # look must agree (G228).
        db.execute("BEGIN")
        # No `period` at all (the link from Stats) opens on the newest month with
        # content; a supplied but bad one still falls back to the current month.
        chosen = (wrapups.latest_period(db, today) if period is None
                  else wrapups.parse_period(period, today))
        summary = wrapups.summarize(db, chosen)
        closer = wrapups.closer_look(db, chosen, with_journal=with_journal)
        filled = wrapups.filled_periods(db, with_journal=with_journal)

    chart_months = None
    if closer and closer.months:
        from app.services import charts
        # Fixed month names and counts: no user text reaches the SVG (G58).
        chart_months = charts.column_chart(
            [(_month_abbr(n), count) for n, count in enumerate(closer.months, 1)],
            name=i18n.gettext("Books per month"))
    return request.app.state.templates.TemplateResponse(
        request,
        "stats_wrapup.html",
        {
            "period": chosen,
            "summary": summary,
            "closer": closer,
            "chart_months": chart_months,
            "period_options": wrapups.period_options(today, filled, chosen),
        },
    )


@router.get("/logs")
async def logs(
    request: Request,
    level: str = "",
    module: str = "",
    q: str = "",
    page: Annotated[int, Query(ge=SQLITE_INT_MIN, le=MAX_PAGE)] = 1,
    _=Depends(require_server_admin()),
):
    per_page = 100
    conditions = []
    params: list = []

    if level:
        conditions.append("level = ?")
        params.append(level.upper())
    if module:
        conditions.append("module LIKE ?")
        params.append(f"%{module}%")
    if q:
        conditions.append("message LIKE ?")
        params.append(f"%{q}%")

    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    offset = (max(page, 1) - 1) * per_page

    with get_db() as db:
        total = db.execute(f"SELECT COUNT(*) as c FROM log_entries {where}", params).fetchone()["c"]
        entries = db.execute(
            f"SELECT * FROM log_entries {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            params + [per_page, offset],
        ).fetchall()
        modules = [
            row["module"] for row in db.execute(
                "SELECT DISTINCT module FROM log_entries ORDER BY module"
            ).fetchall()
        ]

    return request.app.state.templates.TemplateResponse(
        request,
        "logs.html",
        {
            "entries": entries,
            "modules": modules,
            "total": total,
            "page": page,
            "per_page": per_page,
            "has_prev": page > 1,
            "has_next": (offset + per_page) < total,
            "filter_level": level,
            "filter_module": module,
            "filter_q": q,
        },
    )


BORROWER_ERROR_MESSAGES = {
    "active": N_("That borrower still has an active loan — check the item in before removing them."),
}


@router.get("/settings")
async def settings(request: Request, user=Depends(require_settings_access())):
    """Settings for a server admin, a library owner, or both.

    Each half of the context is built only for the principal that renders it
    (decision D11): the instance half for a server admin, the library half
    for the active library's owner. An owner's render carries no setting, no
    "saved" marker and no secret flag, even in a branch that does not print.
    """
    from app.config import SECRET_ENV_VARS, is_env_override
    from app.database import get_all_settings
    from app.nav import hideable_tab_states
    from app.services import cover_queue
    ctx = {"media_types": MEDIA_TYPES}
    # Hardcover import and export run on the caller's own account (D14).
    with get_db() as db:
        ctx["has_personal_hardcover"] = bool(user_settings.effective_hardcover_token(db, user["id"]))
    if user["role"] == "admin":
        # Known codes only — never reflect the raw query param into the template.
        borrower_error = BORROWER_ERROR_MESSAGES.get(request.query_params.get("borrower_error"))
        borrower_error_message = i18n.gettext(borrower_error) if borrower_error else None
        with get_db() as db:
            locations = location_svc.location_tree(db)
            location_series = series_defaults.series_by_location(db)
            # Excludes items dismissed from the cover-review queue
            # (items.cover_review_dismissed, migration 32) — this figure and the
            # /cover-review entry point's count are the same number, and an item
            # marked "not available" there should stop being counted here too.
            missing_covers = db.execute(
                "SELECT COUNT(*) AS c FROM items_live "
                "WHERE (cover_path IS NULL OR TRIM(cover_path) = '') AND cover_review_dismissed = 0"
            ).fetchone()["c"]
            cover_queue_stats = cover_queue.stats()
            # Carries each borrower's *returned* loan count for the delete
            # confirmation's copy. Returned rows only: the dialog fires before the
            # POST, so before the active-loan guard — counting an open loan here
            # would tell the user a current loan is a "past loan record".
            borrowers = db.execute(
                "SELECT b.*, "
                "COALESCE(SUM(CASE WHEN c.checked_in IS NOT NULL THEN 1 ELSE 0 END), 0) "
                "AS returned_loan_count "
                "FROM borrowers_live b "
                "LEFT JOIN checkouts_live c ON c.borrower_id = b.id "
                "GROUP BY b.id ORDER BY b.name"
            ).fetchall()
            share_links = db.execute(
                "SELECT s.*, (s.expires_at IS NOT NULL AND s.expires_at <= datetime('now')) "
                "AS expired, COALESCE(NULLIF(u.display_name, ''), u.username) AS creator_name "
                "FROM share_links_live s LEFT JOIN users u ON u.id = s.created_by "
                "ORDER BY s.created_at DESC"
            ).fetchall()
            tags = tags_svc.list_tags_with_counts(db)
        ctx.update({
            "locations": locations, "location_series": location_series, "share_links": share_links, "borrowers": borrowers,
            "borrower_error_message": borrower_error_message,
            "missing_covers": missing_covers, "cover_queue_stats": cover_queue_stats,
            "tags": tags,
        })
    if user["is_server_admin"]:
        with get_db() as db:
            settings = get_all_settings(db)
            item_count = db.execute("SELECT COUNT(*) as c FROM items_live").fetchone()["c"]
            # The raw row, so a token that no longer decrypts still counts: it
            # blocks an address change, so the page must offer to remove it.
            abs_token_stored = db.execute(
                "SELECT 1 FROM settings WHERE key = 'abs_token' AND value != ''"
            ).fetchone() is not None
            # The same reason: a stored OpenAI key blocks an address change.
            openai_key_stored = db.execute(
                "SELECT 1 FROM settings WHERE key = 'openai_api_key' AND value != ''"
            ).fetchone() is not None
            game_platforms_list = db.execute(
                "SELECT * FROM game_platforms ORDER BY sort_order, name"
            ).fetchall()
            custom_links_rows = custom_links_svc.configured(db)
        # Always the full number of rows, the unused ones blank.
        custom_links_rows += [custom_links_svc.CustomLink("", "")] * (
            custom_links_svc.MAX_LINKS - len(custom_links_rows))
        # Iterate the env map, not `settings`: `get_all_settings` carries only keys
        # with a row, so an env-only credential is absent from it (G15) and a
        # comprehension over it can never see one. Keys here — `is_env_override`
        # takes a settings key, not a shell variable name.
        env_overrides = {k for k in SECRET_ENV_VARS if is_env_override(k)}
        # Both inputs to each hideable tab's visibility, for the Navigation card.
        # Deliberately called with no argument: `settings` above comes from
        # `get_all_settings`, which only carries keys that have a row in the
        # table — a credential supplied purely by env var (HARDCOVER_TOKEN) is
        # missing from it, and the card would claim Discover is unconfigured
        # while the nav bar shows it. The no-arg path reads the same env-aware
        # snapshot the nav itself uses.
        hideable_nav_tab_states = hideable_tab_states()
        # Outside the `with` above: the probes open their own connections (G112).
        from app.features import feature_rows
        features_rows = feature_rows()
        # From the same rows, so the marker and the list below it agree.
        profile_rows = features.profile_rows(features_rows)
        current_profile = next((p["name"] for p in profile_rows if p["current"]), None)
        # Never hand decrypted credentials to the template — it only needs to know
        # whether one is saved. Fields are write-only; blank submit keeps the value.
        from app.crypto import SENSITIVE_KEYS
        # Two flags, because for an env-only credential these differ. `secrets_saved`
        # means "there is a row in `settings`" — the right question for the clear
        # checkbox (only a row can be deleted) and the "Saved" placeholder.
        secrets_saved = {k: bool(settings.get(k)) for k in SENSITIVE_KEYS}
        # `secrets_present` means "a credential is available", which an env var
        # supplies with no row at all (G15, issue #39). It gates the Test buttons and
        # — via `data-abs-saved` — Audiobookshelf's Sync Now (issue #41), which reads
        # availability because /stream syncs from the stored credentials and never
        # from the form. It deliberately does not feed the clear checkbox: making
        # `secrets_saved` itself env-aware would offer a "Remove saved key" checkbox
        # that cannot remove an env credential.
        secrets_present = {k: secrets_saved[k] or k in env_overrides for k in SENSITIVE_KEYS}
        # `abs_url` needs its own flag: it has a SECRET_ENV_VARS entry but is not a
        # SENSITIVE_KEY (it is not a credential), so `secrets_present` has no member
        # for it — and both Audiobookshelf actions gate on the URL: Test on typed-or-
        # present, Sync Now on presence alone (issue #41).
        abs_url_present = bool(settings.get("abs_url")) or "abs_url" in env_overrides
        price_alert_last_run_display = price_alerts.describe_last_run(
            settings.get("price_alert_last_run"), settings.get("price_alert_last_summary"))
        release_radar_last_run_display = release_radar.describe_last_run(
            settings.get("release_radar_last_run"), settings.get("release_radar_last_summary"))
        for k in SENSITIVE_KEYS:
            if k in settings:
                settings[k] = ""
        # Show the image size Shelf really uses. The card posts both sizes, so
        # an unusable one kept in the hidden provider's field would come back
        # with every save.
        for k in ("openai_ingest_long_edge", "ollama_ingest_long_edge"):
            if k in settings:
                settings[k] = str(tiling.stored_long_edge(settings[k]) or "")
        ctx.update({
            "shelf_build": version.current(),
            "settings": settings, "item_count": item_count, "secrets_saved": secrets_saved,
            "secrets_present": secrets_present, "abs_url_present": abs_url_present,
            "abs_token_stored": abs_token_stored,
            "openai_key_stored": openai_key_stored,
            "min_image_size": MIN_INGEST_LONG_EDGE,
            "max_image_size": MAX_INGEST_LONG_EDGE,
            "game_platforms_list": game_platforms_list,
            "hideable_nav_tab_states": hideable_nav_tab_states,
            "feature_rows": features_rows,
            "profile_rows": profile_rows,
            "current_profile": current_profile,
            "price_alert_last_run_display": price_alert_last_run_display,
            "price_alert_default_threshold": price_alerts.DEFAULT_THRESHOLD_PCT,
            "price_alert_max_threshold": price_alerts.MAX_THRESHOLD_PCT,
            "price_alert_default_cap": price_alerts.DEFAULT_NIGHTLY_CAP,
            "price_alert_max_cap": price_alerts.MAX_NIGHTLY_CAP,
            "release_radar_last_run_display": release_radar_last_run_display,
            "release_radar_default_cap": release_radar.DEFAULT_CAP,
            "release_radar_max_cap": release_radar.MAX_CAP,
            "buy_links_bookshop_hosts": buy_links_svc.BOOKSHOP_HOSTS,
            "buy_links_amazon_hosts": buy_links_svc.AMAZON_HOSTS,
            "price_links_ebay_hosts": price_links_svc.EBAY_HOSTS,
            "custom_links_rows": custom_links_rows,
            "custom_links_max_name": custom_links_svc.MAX_NAME,
            "custom_links_max_url": custom_links_svc.MAX_URL,
        })
    return request.app.state.templates.TemplateResponse(request, "settings.html", ctx)
