"""First-class periodical catalogue and 977 scan confirmation routes."""

from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.row_ids import RowId, StoredInt
from app import i18n
from app.auth import page_owner as request_page_owner, require_role
from app.features import feature_enabled, require_feature
from app.config import HTTP_TIMEOUT, MEDIA_TYPES
from app.database import get_db, get_setting
from app.routers import items_common, scan_check
from app.services import (cover_queue, item_add, periodical_google, periodical_records, periodical_scan,
                          periodicals, private_guard)
from app.services import restore_report
from app.services.item_write import UnknownLocationError, insert_item, validated_location_id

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

    The confirm form names the page's owner in its address (`AuthMiddleware`
    checks it). Search, **Use result** and a refused confirm redraw the card:
    they hand on the first card's value (`sent`), because somebody else may have
    signed in since and their own value would pass the check."""
    return sent if sent is not None else request_page_owner(request.state.user, request.state.reading_as)


def _confirm_card(
    request: Request,
    candidate: dict,
    *,
    raw_barcode: str,
    location_id: int | None,
    mode: str,
    page_owner: str | None = None,
    notice: str | None = None,
    typed: dict | None = None,
    refusal: str | None = None,
    location_gone: bool = False,
):
    """The only builder of the confirm card.

    `typed` holds the issue fields to hand back, and `refusal` says why nothing
    was filed; a first card has neither. `location_gone` says that the chosen
    location was dropped because it no longer exists.
    """
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/periodical_scan_result.html",
        {
            "candidate": candidate,
            "raw_barcode": raw_barcode,
            "location_id": location_id,
            "mode": mode if mode in {"add", "wishlist"} else "add",
            "notice": notice,
            "page_owner": _card_owner(request, page_owner),
            "typed": typed or {},
            "refusal": refusal,
            "location_gone": location_gone,
        },
    )


def _location_is_gone(location_id: int | None) -> bool:
    """Whether the chosen location was deleted. Opens its own connection (G112)."""
    with get_db() as db:
        try:
            validated_location_id(db, location_id)
        except UnknownLocationError:
            return True
    return False


def _publication_of(db, item_id: int) -> dict | None:
    """The publication an issue is filed under, which need not be the typed one."""
    row = db.execute(
        """SELECT p.id, p.title FROM periodical_issues pi
           JOIN periodical_publications_live p ON p.id = pi.publication_id
           WHERE pi.item_id = ?""",
        (item_id,),
    ).fetchone()
    return dict(row) if row else None


def _with_toast(response, header: str):
    """The confirm route's card with its toast, which no script of the page words."""
    response.headers["HX-Trigger"] = header
    return response


def _title_toast(message: str, title: str, toast_type: str = "success") -> str:
    return items_common._toast_header(message % {"title": title[:50]}, toast_type)


def _assist_message(message: str, *, from_result: bool = False) -> HTMLResponse:
    """Return an HTMX-visible assisted-search message without a silent 4xx.

    **Use result** targets the whole scan card. `from_result` sends its refusal
    to the message place under the pressed result instead, so the confirmation
    form and the results stay and the user can try another one.
    """
    headers = {
        "HX-Retarget": "next [data-use-result-message]",
        "HX-Reswap": "innerHTML",
    } if from_result else None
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

    rows = private_guard.prefer_shared(db.execute(
        """SELECT i.*, l.name AS location_name
           FROM periodical_issues pi
           JOIN items_live i ON i.id = pi.item_id
           LEFT JOIN locations_live l ON l.id = i.location_id
           WHERE pi.barcode_ean = ? AND pi.barcode_supplement = ?
           ORDER BY i.id""",
        (serial.ean13, serial.supplement),
    ).fetchall())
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
    asks = scan_check.active(request) is not None  # then a wish is not bought yet (#340)
    already = {"message": i18n.gettext("This periodical issue is already in the collection")}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: a held wish is bought below
        existing = _find_periodical_item(db, raw)
        if existing and not asks:
            bought = item_add.answer_holder(
                db, existing["id"], owned=mode != "wishlist", location_id=location_id).bought
    if existing and asks:
        return scan_check.held(request, templates, code=serial.full_code, log_type="magazine",
                               holder=existing, key={}, extra=already)
    if existing:
        return items_common._duplicate_card(
            request, templates, serial.full_code, "magazine", existing, bought, mode,
            extra=None if bought else already,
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

    return _confirm_card(request, candidate, raw_barcode=serial.full_code,
                         location_id=location_id, mode=mode, notice=notice)


def _google_failure(outcome: str) -> str | None:
    """What to say when Google Books did not answer; None when it did."""
    return {
        "rate_limited": i18n.gettext("Google Books is rate-limiting requests. Try again in a minute, or use the exact-barcode link below."),
        "rejected": i18n.gettext("Google Books rejected the key. A server admin can check it in Settings. You can also search for the exact barcode below."),
        "transport_failed": i18n.gettext("Google Books could not be reached. Try again, or use the exact-barcode link below."),
    }.get(outcome)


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
            "search_notice": _google_failure(result.outcome),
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
        return _assist_message(i18n.gettext("A valid periodical barcode is required"), from_result=True)

    with get_db() as db:
        api_key = get_setting(db, "google_books_api_key") or None
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await periodical_google.lookup_issue(volume_id, client, api_key=api_key)
    if not result.found or not isinstance(result.payload, dict):
        return _assist_message(
            _google_failure(result.outcome)
            or i18n.gettext("That magazine result is no longer available. Try another result."),
            from_result=True,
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
    return _confirm_card(
        request, candidate, raw_barcode=serial.full_code, location_id=location_id, mode=mode,
        page_owner=page_owner,
        notice=i18n.gettext("Google Books result selected. Confirm the concrete issue details before adding it."),
    )


@router.post("/api/periodicals/confirm")
async def confirm_periodical_issue(
    request: Request,
    page_owner: str | None = Query(None),
    raw_barcode: str = Form(""),
    publication_title: str = Form(""),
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
    """Create one concrete issue after the user confirms its issue identity.

    Every answer is a card for the confirm card's place, with its toast in the
    header. A refusal is the same confirm card with what was typed, at status
    200, because htmx swaps no 4xx.
    """
    templates = request.app.state.templates
    serial = periodicals.parse_barcode(raw_barcode)
    publication_title = publication_title.strip()
    if mode not in {"add", "wishlist"}:
        mode = "add"

    def refuse(reason: str | None = None):
        # A deleted location would refuse every later try too, so it is dropped
        # and named beside any other reason.
        location_gone = _location_is_gone(location_id)
        if location_gone:
            reason = " · ".join(filter(None, (reason, i18n.gettext("Selected location no longer exists"))))
        card = _confirm_card(
            request,
            {
                "publication_title": publication_title,
                "publisher": publisher,
                "language": language,
                "issn": publication_issn,
                "barcode_ean": serial.ean13 if serial else None,
                "barcode_supplement": serial.supplement if serial else None,
                "issue_date": issue_date,
                "cover_url": cover_url,
            },
            raw_barcode=serial.full_code if serial else raw_barcode,
            location_id=None if location_gone else location_id,
            mode=mode,
            page_owner=page_owner,
            typed={"volume": volume, "issue_number": issue_number, "cover_date_label": cover_date_label},
            refusal=reason,
            location_gone=location_gone,
        )
        return _with_toast(card, items_common._toast_header(reason, "error"))

    if serial is None or not publication_title:
        return refuse(i18n.gettext("A valid periodical barcode and publication title are required"))

    title = _issue_title(
        publication_title,
        issue_number=issue_number,
        issue_date=issue_date,
        cover_date_label=cover_date_label,
    )
    answer = existing = None
    try:
        # The scanned carrier remains the issue-barcode identity. An explicit,
        # checksum-valid ISSN can correct only the publication identity when
        # stronger evidence (provider result or printed masthead) proves the
        # 977-derived hint is misleading.
        confirmed_issn = periodicals.normalise_issn(publication_issn) or serial.issn
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")  # G18: the lookup and the write see one state
            # Look up before writing: a re-confirmed issue answers without
            # touching any publication, so an overridden ISSN cannot leave an
            # empty publication behind.
            known_publication_id = periodical_records.find_publication(
                db, title=publication_title, issn=confirmed_issn
            )
            item_id = periodical_records.find_duplicate_issue(
                db,
                known_publication_id,
                volume=volume,
                issue_number=issue_number,
                issue_date=issue_date,
                barcode_ean=serial.ean13,
                barcode_supplement=serial.supplement,
            )
            if item_id:
                # The only periodical restore path: `find_duplicate_issue` sees a
                # trashed issue, whose item page would not open until it is restored.
                answer = item_add.answer_holder(
                    db, item_id, owned=mode != "wishlist", location_id=location_id)
                existing = dict(db.execute(
                    "SELECT id, title FROM items_live WHERE id = ?", (item_id,)).fetchone())
            else:
                publication_id = periodical_records.upsert_publication(
                    db,
                    title=publication_title,
                    issn=confirmed_issn,
                    publisher=publisher.strip() or None,
                    language=language.strip() or None,
                )
                item_id = insert_item(
                    db,
                    title=title,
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
            publication = _publication_of(db, item_id)
    except UnknownLocationError:
        return refuse()
    except ValueError as exc:  # a wrong ISSN, or an item value the write funnel refuses
        return refuse(str(exc))

    # The publication's page is closed while its feature is off.
    link = {"publication": publication if feature_enabled("periodicals") else None}

    # A wish that was in Trash is both bought and restored; the card says bought.
    if answer and (answer.bought or answer.outcome != "restored"):
        card = items_common._duplicate_card(
            request, templates, serial.full_code, "magazine", existing, answer.bought, mode, extra=link)
        toast = (_title_toast(i18n.gettext("Now owned: %(title)s"), existing["title"]) if answer.bought
                 else _title_toast(i18n.gettext("Already in Shelf: %(title)s"), existing["title"], "warning"))
        return _with_toast(card, toast)

    if answer:
        status = "restored"
        shown = restore_report.restored_card(item_id) or {"title": existing["title"]}
        toast = _title_toast(i18n.gettext("Restored from Trash: %(title)s"), shown["title"])
    else:
        status = "wishlisted" if mode == "wishlist" else "added"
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
        shown = {"title": title, "cover_pending": bool(selected_cover_url)}
        toast = items_common._added_toast(title, status, mode)

    items_common._log_scan(serial.full_code, "magazine", status, item_id, mode)
    label = MEDIA_TYPES["magazine"]  # outside gettext(), which would collect the key
    card = templates.TemplateResponse(
        request,
        "fragments/scan_result.html",
        {
            "status": status,
            "isbn": serial.full_code,
            "item_id": item_id,
            "source": "ISSN",
            "media_type": "magazine",
            "media_type_label": i18n.gettext(label),
            **shown,
            **link,
        },
    )
    return _with_toast(card, toast)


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
