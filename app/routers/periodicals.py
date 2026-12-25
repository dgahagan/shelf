"""First-class periodical catalogue and 977 scan confirmation routes."""

from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.row_ids import RowId, StoredInt
from app import i18n
from app.auth import page_owner as request_page_owner, read_cookie, require_role
from app.features import require_feature
from app.config import HTTP_TIMEOUT
from app.database import get_db, get_setting
from app.routers import items_common
from app.services import cover_queue, item_add, periodical_google, periodical_records, periodical_scan, periodicals
from app.services.item_write import ItemValueError, insert_item

router = APIRouter()


def _issue_title(
    publication: str,
    *,
    issue_number: str | None = None,
    issue_date: str | None = None,
    cover_date_label: str | None = None,
) -> str:
    publication = publication.strip()
    if issue_number and issue_number.strip():
        return f"{publication} — No. {issue_number.strip()}"
    if cover_date_label and cover_date_label.strip():
        return f"{publication} — {cover_date_label.strip()}"
    if issue_date and issue_date.strip():
        return f"{publication} — {issue_date.strip()}"
    return publication


def _issue_year(issue_date: str | None) -> int | None:
    value = (issue_date or "").strip()
    return int(value[:4]) if len(value) >= 4 and value[:4].isdigit() else None


def _scan_context(raw_barcode: str):
    serial = periodicals.parse_barcode(raw_barcode)
    if serial is None:
        raise ValueError(i18n.gettext("A valid periodical barcode is required"))
    return serial


def _card_owner(request: Request, sent: str | None = None) -> str:
    """Whom the page holding this card was drawn for.

    The confirm form is a plain form, so it names the page's owner in its action
    (`AuthMiddleware` checks it). Search and **Use result** are GETs and redraw
    the card: they hand on the first card's value (`sent`), because somebody else
    may have signed in since and their own value would pass the check."""
    return sent if sent is not None else request_page_owner(request.state.user, request.state.reading_as)


def _assist_message(message: str, *, raw_barcode: str | None = None) -> HTMLResponse:
    """Return an HTMX-visible assisted-search message without a silent 4xx.

    A selected result targets the whole scan card. For a valid scan we retarget
    refusals back into the assisted-results slot so the confirmation form stays
    intact and the user can try another result.
    """
    headers = None
    serial = periodicals.parse_barcode(raw_barcode or "")
    if serial is not None:
        headers = {
            "HX-Retarget": f"#periodical-assisted-{serial.full_code}",
            "HX-Reswap": "innerHTML",
        }
    return HTMLResponse(
        '<p class="text-xs text-shelf-warning">' + message + "</p>",
        status_code=200,
        headers=headers,
    )


def find_periodical_item(raw: str) -> dict | None:
    """Resolve a stored issue only from a full 977 + supplement identity.

    A 977 carrier identifies the publication, not one concrete issue. A
    carrier-only scan must therefore never resolve to an existing issue even
    when only one issue currently uses that carrier: doing so would make the
    next issue a false duplicate. The add-on is required at this identity
    boundary.
    """
    with get_db() as db:
        return _find_periodical_item(db, raw)


def _find_periodical_item(db, raw: str) -> dict | None:
    """`find_periodical_item` on the caller's connection, so a scan can answer
    the issue under the lock it was found with (G18)."""
    serial = periodicals.parse_barcode(raw)
    if serial is None or not serial.supplement:
        return None

    rows = db.execute(
        """SELECT i.*, l.name AS location_name
           FROM periodical_issues pi
           JOIN items_live i ON i.id = pi.item_id
           LEFT JOIN locations_live l ON l.id = i.location_id
           WHERE pi.barcode_ean = ? AND pi.barcode_supplement = ?
           ORDER BY i.id LIMIT 2""",
        (serial.ean13, serial.supplement),
    ).fetchall()
    return dict(rows[0]) if len(rows) == 1 else None


async def render_scan_candidate(
    request: Request,
    templates,
    raw: str,
    location_id: int | None,
    mode: str,
):
    """Render publication metadata plus issue-confirmation fields for a 977 scan."""
    serial = periodicals.parse_barcode(raw)
    if serial is None:
        return HTMLResponse(i18n.gettext("Not a valid periodical barcode"), status_code=400)

    bought = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: a held wish is bought below
        existing = _find_periodical_item(db, raw)
        if existing:
            bought = item_add.answer_holder(
                db, existing["id"], owned=mode != "wishlist", location_id=location_id).bought
    if existing:
        return items_common._duplicate_card(
            request, templates, serial.full_code, "magazine", existing, bought, mode,
            extra=None if bought else {
                "message": i18n.gettext("This periodical issue is already in the collection")},
        )

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await periodical_scan.resolve_barcode(raw, client)
    candidate = result.payload if isinstance(result.payload, dict) else {}
    items_common._log_scan(serial.full_code, "magazine", "periodical_confirm", mode=mode)
    notice = None
    if not result.found:
        notice = {
            "rate_limited": i18n.gettext("The ISSN metadata source is rate-limiting requests. The barcode was decoded; confirm the publication below."),
            "transport_failed": i18n.gettext("The ISSN metadata source could not be reached. The barcode was decoded; confirm the publication below."),
            "rejected": i18n.gettext("The ISSN metadata source rejected the lookup. The barcode was decoded; confirm the publication below."),
            "no_match": i18n.gettext("No publication metadata was returned for this ISSN. Enter the publication title below."),
        }.get(result.outcome, i18n.gettext("Publication metadata was unavailable; confirm the publication below."))

    return templates.TemplateResponse(
        request,
        "fragments/periodical_scan_result.html",
        {
            "candidate": candidate,
            "raw_barcode": serial.full_code,
            "location_id": location_id,
            "mode": mode if mode in {"add", "wishlist"} else "add",
            "notice": notice,
            "csrf_token": read_cookie(request, "csrf_token", ""),
            "page_owner": _card_owner(request),
        },
    )


@router.get("/api/periodicals/assist/search")
async def assisted_periodical_search(
    request: Request,
    q: str = Query("", max_length=120),
    raw_barcode: str = Query(..., max_length=32),
    location_id: StoredInt | None = Query(None),
    mode: str = Query("add"),
    page_owner: str | None = Query(None),
    _=Depends(require_role("editor")),
):
    try:
        _scan_context(raw_barcode)
    except ValueError:
        return _assist_message(i18n.gettext("A valid periodical barcode is required"))

    with get_db() as db:
        api_key = get_setting(db, "google_books_api_key") or None
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await periodical_google.search_issues(q, client, api_key=api_key)
    candidates = result.payload if result.found and isinstance(result.payload, list) else []
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/periodical_assisted_results.html",
        {
            "candidates": candidates,
            "raw_barcode": raw_barcode,
            "location_id": location_id,
            "mode": mode if mode in {"add", "wishlist"} else "add",
            "query": q.strip(),
            "page_owner": _card_owner(request, page_owner),
            "search_outcome": result.outcome,
        },
    )


@router.get("/api/periodicals/assist/select")
async def assisted_periodical_select(
    request: Request,
    volume_id: str = Query(..., max_length=80),
    raw_barcode: str = Query(..., max_length=32),
    location_id: StoredInt | None = Query(None),
    mode: str = Query("add"),
    page_owner: str | None = Query(None),
    _=Depends(require_role("editor")),
):
    try:
        serial = _scan_context(raw_barcode)
    except ValueError:
        return _assist_message(i18n.gettext("A valid periodical barcode is required"))

    with get_db() as db:
        api_key = get_setting(db, "google_books_api_key") or None
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await periodical_google.lookup_issue(volume_id, client, api_key=api_key)
    if not result.found or not isinstance(result.payload, dict):
        return _assist_message(
            i18n.gettext("That magazine result is no longer available. Try another result."),
            raw_barcode=serial.full_code,
        )

    issue = result.payload
    confirmed_issn = serial.issn
    try:
        confirmed_issn = periodicals.normalise_issn(issue.get("issn")) or serial.issn
    except ValueError:
        # Provider metadata must never make a valid scan unconfirmable. Keep
        # the checksum-valid ISSN derived from the printed 977 carrier instead.
        pass

    candidate = {
        "publication_title": issue.get("title"),
        "publisher": issue.get("publisher"),
        "language": issue.get("language"),
        "issn": confirmed_issn,
        "barcode_ean": serial.ean13,
        "barcode_supplement": serial.supplement,
        "issue_date": issue.get("issue_date"),
        "cover_url": issue.get("cover_url"),
    }
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/periodical_scan_result.html",
        {
            "candidate": candidate,
            "raw_barcode": serial.full_code,
            "location_id": location_id,
            "mode": mode if mode in {"add", "wishlist"} else "add",
            "notice": i18n.gettext("Google Books result selected. Confirm the concrete issue details before adding it."),
            "csrf_token": read_cookie(request, "csrf_token", ""),
            "page_owner": _card_owner(request, page_owner),
        },
    )


@router.post("/api/periodicals/confirm")
async def confirm_periodical_issue(
    raw_barcode: str = Form(...),
    publication_title: str = Form(...),
    publication_issn: str = Form(""),
    publisher: str = Form(""),
    language: str = Form(""),
    volume: str = Form(""),
    issue_number: str = Form(""),
    issue_date: str = Form(""),
    cover_date_label: str = Form(""),
    cover_url: str = Form(""),
    location_id: StoredInt | None = Form(None),
    mode: str = Form("add"),
    _=Depends(require_role("editor")),
):
    """Create one concrete issue after the user confirms its issue identity."""
    serial = periodicals.parse_barcode(raw_barcode)
    publication_title = publication_title.strip()
    if serial is None or not publication_title:
        return HTMLResponse(i18n.gettext("A valid periodical barcode and publication title are required"), status_code=400)
    if mode not in {"add", "wishlist"}:
        mode = "add"

    try:
        # The scanned carrier remains the issue-barcode identity. An explicit,
        # checksum-valid ISSN can correct only the publication identity when
        # stronger evidence (provider result or printed masthead) proves the
        # 977-derived hint is misleading.
        confirmed_issn = periodicals.normalise_issn(publication_issn) or serial.issn
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")  # G18: the lookup and the write see one state
            # Look up before writing: a re-confirmed issue redirects without
            # touching any publication, so an overridden ISSN cannot leave an
            # empty publication behind.
            known_publication_id = periodical_records.find_publication(
                db, title=publication_title, issn=confirmed_issn
            )
            existing_id = periodical_records.find_duplicate_issue(
                db,
                known_publication_id,
                volume=volume,
                issue_number=issue_number,
                issue_date=issue_date,
                barcode_ean=serial.ean13,
                barcode_supplement=serial.supplement,
            )
            if existing_id:
                # The only periodical restore path: `find_duplicate_issue` sees a
                # trashed issue, whose item page would not open until it is restored.
                item_add.answer_holder(
                    db, existing_id, owned=mode != "wishlist", location_id=location_id)
                return RedirectResponse(f"/item/{existing_id}", status_code=303)

            publication_id = periodical_records.upsert_publication(
                db,
                title=publication_title,
                issn=confirmed_issn,
                publisher=publisher.strip() or None,
                language=language.strip() or None,
            )

            item_id = insert_item(
                db,
                title=_issue_title(
                    publication_title,
                    issue_number=issue_number,
                    issue_date=issue_date,
                    cover_date_label=cover_date_label,
                ),
                media_type="magazine",
                publisher=publisher.strip() or None,
                publish_year=_issue_year(issue_date),
                location_id=location_id,
                owned=0 if mode == "wishlist" else 1,
                wishlisted=(mode == "wishlist"),
                source="issn",
            )
            periodical_records.link_issue(
                db,
                item_id=item_id,
                publication_id=publication_id,
                volume=volume,
                issue_number=issue_number,
                issue_date=issue_date,
                barcode_ean=serial.ean13,
                barcode_supplement=serial.supplement,
                cover_date_label=cover_date_label,
            )
    except ItemValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)

    selected_cover_url = cover_url.strip()
    if selected_cover_url:
        # A magazine must never fall through to the generic book title/author
        # recovery path if this provider image fails. The exact URL is still
        # checked by covers.download_cover's trusted-domain allowlist.
        cover_queue.enqueue(
            item_id,
            hints={
                "cover_url": selected_cover_url,
                "skip_title_search": True,
            },
        )

    return RedirectResponse(f"/periodicals/{publication_id}", status_code=303)


@router.get("/periodicals")
async def periodicals_page(request: Request, _=Depends(require_role("viewer")),
                           __=Depends(require_feature("periodicals"))):
    with get_db() as db:
        publications = db.execute(
            """SELECT p.*, COUNT(il.id) AS issue_count
               FROM periodical_publications_live p
               LEFT JOIN periodical_issues pi ON pi.publication_id = p.id
               LEFT JOIN items_live il ON il.id = pi.item_id
               GROUP BY p.id
               ORDER BY p.title COLLATE NOCASE"""
        ).fetchall()
    return request.app.state.templates.TemplateResponse(
        request, "periodicals.html", {"publications": publications}
    )


@router.get("/periodicals/{publication_id}")
async def publication_page(
    request: Request,
    publication_id: RowId,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("periodicals")),
):
    with get_db() as db:
        publication = db.execute(
            "SELECT * FROM periodical_publications_live WHERE id = ?", (publication_id,)
        ).fetchone()
        if not publication:
            return RedirectResponse("/periodicals", status_code=303)
        issues = periodical_records.issues_for_publication(db, publication_id)
    return request.app.state.templates.TemplateResponse(
        request,
        "periodical_publication.html",
        {"publication": publication, "issues": issues},
    )
