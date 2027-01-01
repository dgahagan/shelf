"""First-class periodical catalogue and 977 scan confirmation routes."""

from __future__ import annotations

import html

import httpx
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.row_ids import RowId, StoredInt
from app import config as app_config
from app import i18n, numbers
from app.auth import _raise_insufficient_role, page_owner as request_page_owner, require_role
from app.features import feature_enabled, require_feature
from app.config import HTTP_TIMEOUT, MEDIA_TYPES
from app.database import get_db, get_setting
from app.routers import items_common, scan_check
from app.services import (cover_queue, duplicates, item_add, item_write, membership, periodical_google, periodical_issues,
                          periodical_records, periodical_scan, periodicals,
                          private_guard, provider_result)
from app.services import restore_report
from app.services import tags as tags_svc
from app.services.item_write import UnknownLocationError, validated_location_id

router = APIRouter()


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
    known: list[dict] | None = None,
):
    """The only builder of the confirm card.

    `typed` holds the issue fields to hand back, and `refusal` says why nothing
    was filed; a first card has neither. `location_gone` says that the chosen
    location was dropped because it no longer exists. `known` are the issues
    that the scanned one can be; the card offers to join one.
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
            "known": known or [],
        },
    )


def _known_issues(title: str | None, issn: str | None, *, supplement: str | None = None,
                  entry: dict | None = None) -> list[dict]:
    """The issues that the confirm card asks about, each with its `choice` text.
    Opens its own connection (G112).

    None while the title is not that of the ISSN: the confirm refuses any of them then.
    """
    with get_db() as db:
        if periodical_issues.is_other_title(periodical_issues.title_with_issn(db, issn), title or ""):
            return []
        known = periodical_records.issues_to_ask_about(
            db, title=title, issn=issn, entry=entry or {}, supplement=supplement)
    return [{**row, "choice": periodical_issues.choice_of(row)} for row in known]


def _with_known_title(candidate: dict) -> dict:
    """The card proposes the title that Shelf has for the ISSN: a person may have
    corrected the one of the register. Opens its own connection (G112)."""
    with get_db() as db:
        known = periodical_issues.title_with_issn(db, _issn_or_none(candidate.get("issn") or ""))
    return {**candidate, "publication_title": known} if known else candidate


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


def _title_toast(message: str, title: str, toast_type: str = "success", *, events=()) -> str:
    if len(title) > 50 and " — " in title:  # the issue is what tells two of them apart
        name, _dash, issue = title.rpartition(" — ")
        title = f"{name[:max(10, 46 - len(issue))]}… — {issue}"
    return items_common._toast_header(message % {"title": title[:50]}, toast_type, events=events)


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

    candidate = _with_known_title(candidate)
    return _confirm_card(request, candidate, raw_barcode=serial.full_code,
                         location_id=location_id, mode=mode, notice=notice,
                         known=_known_issues(candidate.get("publication_title"), serial.issn,
                                             supplement=serial.supplement))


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

    candidate = _with_known_title({
        "publication_title": issue.get("title"),
        "publisher": issue.get("publisher"),
        "language": issue.get("language"),
        "issn": confirmed_issn,
        "barcode_ean": serial.ean13,
        "barcode_supplement": serial.supplement,
        "issue_date": issue.get("issue_date"),
        "cover_url": issue.get("cover_url"),
    })
    return _confirm_card(
        request, candidate, raw_barcode=serial.full_code, location_id=location_id, mode=mode,
        page_owner=page_owner, known=_known_issues(
            candidate["publication_title"], confirmed_issn, supplement=serial.supplement),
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
    join: str = Form(""),
    listed: str = Form(""),
    _=Depends(require_role("editor")),
):
    """Create one concrete issue after the user confirms its issue identity.

    `join` answers the card's question about issues that are here already: an item
    id, `new`, or blank when it was not asked or not answered.
    A blank is asked for only while one of them could be the scanned issue.
    `listed` holds the item ids the card showed with the question, so that `new`
    says nothing about an issue that only what was typed afterwards brings in.

    Every answer is a card for the confirm card's place, with its toast in the
    header. A refusal is the same confirm card with what was typed, at status
    200, because htmx swaps no 4xx.
    """
    serial = periodicals.parse_barcode(raw_barcode)
    publication_title = publication_title.strip()
    if mode not in {"add", "wishlist"}:
        mode = "add"

    issue = periodical_issues.Issue(volume, issue_number, issue_date, cover_date_label)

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
            typed={"volume": volume, "issue_number": issue_number, "cover_date_label": cover_date_label,
                   "join": join},
            refusal=reason,
            location_gone=location_gone,
            known=_known_issues(
                publication_title, _issn_or_none(publication_issn) or (serial and serial.issn),
                supplement=serial and serial.supplement, entry=issue.as_row()),
        )
        return _with_toast(card, items_common._toast_header(reason, "error"))

    if serial is None or not publication_title:
        return refuse(i18n.gettext("A valid periodical barcode and publication title are required"))

    try:
        # The scanned carrier remains the issue-barcode identity. An explicit,
        # checksum-valid ISSN can correct only the publication identity when
        # stronger evidence (provider result or printed masthead) proves the
        # 977-derived hint is misleading.
        confirmed_issn = periodicals.normalise_issn(publication_issn) or serial.issn
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")  # G18: the lookup and the write see one state
            joined, others = None, []
            if not _find_periodical_item(db, raw_barcode):  # this very barcode answers whatever is typed
                periodical_issues.refuse_other_title(db, title=publication_title, issn=confirmed_issn)
            if join != "new":
                joined = _joined_issue(
                    db, issue, serial, join, title=publication_title, issn=confirmed_issn,
                    owned=mode != "wishlist")
            else:
                seen = {numbers.whole(item_id, 1) for item_id in listed.split(",")}
                others = [one for one in periodical_records.issues_to_ask_about(
                    db, title=publication_title, issn=confirmed_issn, entry=issue.as_row(),
                    supplement=serial.supplement) if one["item_id"] in seen]
            filed = periodical_issues.file_issue(
                db, issue, title=publication_title, issn=confirmed_issn, publisher=publisher,
                language=language, owned=mode != "wishlist", location_id=location_id,
                source=periodical_records.SCANNED,
                barcode_ean=serial.ean13, barcode_supplement=serial.supplement, join=joined,
                another=join == "new")
            if others and filed.answer is None:
                duplicates.keep_apart(db, filed.item_id, others)
            shown = _shown(db, filed.item_id)
    except UnknownLocationError:
        return refuse()
    except ValueError as exc:  # a wrong ISSN, or an item value the write funnel refuses
        return refuse(str(exc))

    return _filed_card(request, filed, shown, code=serial.full_code, mode=mode, source="ISSN",
                       cover_url=cover_url.strip())


def _typed_issn(value: str) -> str | None:
    """The ISSN in the form for an issue typed by hand; None only for an empty field."""
    issn = periodicals.normalise_issn(value)
    if not issn and value.strip():
        raise ValueError(i18n.gettext("ISSN must contain seven digits and a valid check character"))
    return issn


def _issn_or_none(value: str) -> str | None:
    try:
        return periodicals.normalise_issn(value)
    except ValueError:
        return None


def _joined_issue(db, issue, serial, join: str, *, title: str, issn: str, owned: bool) -> int | None:
    """The issue that was picked for this scan, if any.

    Refuses (`ValueError`) a pick that is gone, and a missing answer while one
    of those issues could be this one: filing it would silently make a second.
    """
    entry = issue.as_row()
    known = periodical_records.issues_to_ask_about(
        db, title=title, issn=issn, entry=entry, supplement=serial.supplement)
    if join:
        picked = numbers.whole(join, 1)
        if not known:  # the card comes back without the list
            raise ValueError(i18n.gettext(
                "The issue you chose does not fit what is typed now, or it is gone. "
                "Press the button again to add a new issue."))
        if picked not in {row["item_id"] for row in known}:
            raise ValueError(i18n.gettext("That issue is no longer a choice. Choose again."))
        return picked
    if any(row["asks"] for row in known) and not (
            periodical_records.find_duplicate_issue(
                db, periodical_records.find_publication(db, title=title, issn=issn), **entry, to_own=owned,
                barcode_ean=serial.ean13, barcode_supplement=serial.supplement)):
        raise ValueError(i18n.gettext(
            "This can be an issue you already have. Say below whether it is one of them."))
    return None


def _shown(db, item_id: int) -> dict:
    """What a card says about an issue, read in the block that filed it."""
    row = db.execute("SELECT id, title FROM items_live WHERE id = ?", (item_id,)).fetchone()
    return {**dict(row), "publication": _publication_of(db, item_id)}


def _filed_card(request: Request, filed: periodical_issues.Filed, shown: dict, *, code: str,
                mode: str, source: str, cover_url: str = "", events=()):
    """The card and toast for one issue, scanned or typed by hand.

    `events` go out with the toast, except for an issue that was here already
    and did not change.
    """
    templates = request.app.state.templates
    answer, title = filed.answer, shown["title"]
    # The publication's page is closed while its feature is off.
    link = {"publication": shown["publication"] if feature_enabled("periodicals") else None,
            "barcode_joined": filed.joined, "whole_title": True}

    # A wish that was in Trash is both bought and restored; the card says bought.
    if answer and (answer.bought or answer.outcome != "restored"):
        card = items_common._duplicate_card(
            request, templates, code, "magazine", shown, answer.bought, mode, extra=link)
        toast = (_title_toast(i18n.gettext("Now owned: %(title)s"), title, events=events) if answer.bought
                 else _title_toast(i18n.gettext("Already in Shelf: %(title)s"), title, "warning"))
        return _with_toast(card, toast)

    if answer:
        status = "restored"
        details = restore_report.restored_card(filed.item_id, mode) or {"title": title}
        toast = _title_toast(i18n.gettext("Restored from Trash: %(title)s"), details["title"], events=events)
    else:
        status = "wishlisted" if mode == "wishlist" else "added"
        if cover_url:
            # A magazine must never fall through to the generic book title/author
            # recovery path if this provider image fails. The exact URL is still
            # checked by covers.download_cover's trusted-domain allowlist.
            cover_queue.enqueue(filed.item_id, hints={"cover_url": cover_url, "skip_title_search": True})
        details = {"title": title, "cover_pending": bool(cover_url)}
        toast = _title_toast(
            i18n.gettext("Added to wishlist: %(title)s") if mode == "wishlist"
            else i18n.gettext("Added: %(title)s"), title, events=events)

    items_common._log_scan(code, "magazine", status, filed.item_id, mode)
    label = MEDIA_TYPES["magazine"]  # outside gettext(), which would collect the key
    card = templates.TemplateResponse(
        request,
        "fragments/scan_result.html",
        {
            "status": status,
            "isbn": code,
            "item_id": filed.item_id,
            "source": source,
            "media_type": "magazine",
            "media_type_label": i18n.gettext(label),
            **details,
            **link,
        },
    )
    return _with_toast(card, toast)


# --- An issue typed by hand (#312) -------------------------------------------


def _form_refusal(message: str, item: dict | None = None) -> HTMLResponse:
    """Why a hand-filled form was not saved, for the place above its button. The
    form is not redrawn, so nothing typed is lost. `item` is linked to."""
    link = (f' <a href="{app_config.BASE_PATH}/item/{item["id"]}" class="underline">{html.escape(item["title"])}</a>'
            if item else "")
    return HTMLResponse(
        f'<p role="alert" class="text-sm text-shelf-error wrap-anywhere">{html.escape(message)}{link}</p>',
        headers={"HX-Retarget": "find [data-issue-message]", "HX-Reswap": "innerHTML"})


def _publication_options(db) -> list:
    return db.execute(
        "SELECT id, title, issn, publisher, language FROM periodical_publications_live "
        "ORDER BY title COLLATE NOCASE, id").fetchall()


def issue_form(db, *, like: int = 0, publication_id: int = 0) -> dict:
    """What the form for an issue needs: every publication, and the one filled in
    at first, which is that of the item `like` or `publication_id`."""
    issue = (periodical_records.issue_of(db, like) or {}) if like else {}
    wanted = issue.get("publication_id") or publication_id
    publications = _publication_options(db)
    chosen = next((dict(p) for p in publications if p["id"] == wanted), {})
    return {"publications": publications,
            "issue": {"publication_title": chosen.get("title"), "issn": chosen.get("issn")}}


@router.get("/api/periodicals/publication")
async def look_up_publication(
    request: Request,
    publication_issn: str = Query("", max_length=20),
    publication_title: str = Query("", max_length=500),
    publisher: str = Query("", max_length=500),
    issue_host: str = Query("page", max_length=10),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("periodicals")),
):
    """Fill the form's publication from its ISSN: one Shelf has, else the ISSN lookup of a scan."""
    found, error, language = None, None, None
    try:
        issn = _typed_issn(publication_issn)
        if not issn:
            error = i18n.gettext("Enter an ISSN first.")
    except ValueError as exc:
        issn, error = None, str(exc)
    if issn:
        with get_db() as db:
            row = db.execute(
                "SELECT title, publisher, language FROM periodical_publications_live "
                "WHERE issn = ? COLLATE NOCASE", (issn,)).fetchone()
        if row:
            found = dict(row)
        else:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                result = await periodical_scan.resolve_issn(issn, client)
            if result.found and isinstance(result.payload, dict) and result.payload.get("title"):
                found = result.payload
            else:
                error = _issn_failure(result)
    if found:
        publication_title = found["title"]
        publisher = found.get("publisher") or publisher
        language = found.get("language")
    return request.app.state.templates.TemplateResponse(
        request, "fragments/periodical_publication_fields.html",
        {"issue": {"publication_title": publication_title, "issn": issn or publication_issn,
                   "publisher": publisher, "language": language},
         "issue_host": "edit" if issue_host == "edit" else "page",
         "lookup_error": error, "lookup_found": bool(found)})


def _issn_failure(result: provider_result.ProviderResult) -> str:
    return {
        "rate_limited": i18n.gettext("The ISSN lookup is limiting requests. Try again in a minute, or type the title."),
        "no_match": i18n.gettext("No publication was found for this ISSN. Type the title."),
    }.get(result.outcome, i18n.gettext("The ISSN lookup could not be reached. Try again later, or type the title."))


@router.post("/api/periodicals/issues")
async def add_issue_by_hand(
    request: Request,
    publication_title: str = Form(""),
    publication_issn: str = Form(""),
    publisher: str = Form(""),
    language: str = Form(""),
    volume: str = Form(""),
    issue_number: str = Form(""),
    issue_date: str = Form(""),
    cover_date_label: str = Form(""),
    theme: str = Form(""),
    location_id: StoredInt | None = Form(None),
    mode: str = Form("add"),
    tags: str = Form(""),
    reading_status: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("periodicals")),
):
    """Add one issue without a barcode. The answer is a card, as for a scanned one.

    A refusal goes to the form's own message place at status 200, because htmx
    swaps no 4xx. `issue-saved` tells the page to empty the fields of the issue.
    """
    mode = mode if mode == "wishlist" else "add"
    publication_title = " ".join(publication_title.split())
    issue = periodical_issues.Issue(volume, issue_number, issue_date, cover_date_label, theme)
    if not publication_title:
        return _form_refusal(i18n.gettext("Enter the title of the publication."))
    try:
        periodical_issues.check_typed(issue)
        issn = _typed_issn(publication_issn)
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")  # G18
            allowed = membership.actor_may_edit(db)
            if allowed:
                with tags_svc.default_tags(tags), item_write.default_reading_status(reading_status):
                    filed = periodical_issues.file_issue(
                        db, issue, title=publication_title, issn=issn, publisher=publisher,
                        language=language, owned=mode != "wishlist", location_id=location_id,
                        source="manual")
                shown = _shown(db, filed.item_id)
    except UnknownLocationError:
        return _form_refusal(i18n.gettext("Selected location no longer exists"))
    except ValueError as exc:
        return _form_refusal(str(exc))
    if not allowed:
        _raise_insufficient_role(request)
    return _filed_card(request, filed, shown, code="", mode=mode, source="manual",
                       events=("issue-saved",))


@router.post("/api/periodicals/issues/{item_id}")
async def edit_issue(
    request: Request,
    item_id: RowId,
    publication_title: str = Form(""),
    publication_issn: str = Form(""),
    publisher: str = Form(""),
    language: str = Form(""),
    volume: str = Form(""),
    issue_number: str = Form(""),
    issue_date: str = Form(""),
    cover_date_label: str = Form(""),
    theme: str = Form(""),
    drawn_title: str = Form(""),
    drawn_issn: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("periodicals")),
):
    """Save the publication and issue of a magazine, or give a plain one its first."""
    publication_title = " ".join(publication_title.split())
    issue = periodical_issues.Issue(volume, issue_number, issue_date, cover_date_label, theme)
    if not publication_title:
        return _form_refusal(i18n.gettext("Enter the title of the publication."))
    item = None
    try:
        periodical_issues.check_typed(issue)
        issn = _typed_issn(publication_issn)
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")  # G18
            allowed = membership.actor_may_edit(db)
            if allowed:
                item = db.execute(
                    "SELECT id, title, subtitle, publisher, publish_year FROM items_live "
                    "WHERE id = ? AND media_type = 'magazine'", (item_id,)).fetchone()
            if item:
                periodical_issues.edit_issue(
                    db, item, issue, title=publication_title, issn=issn,
                    publisher=publisher or item["publisher"], language=language,
                    drawn_title=" ".join(drawn_title.split()), drawn_issn=drawn_issn)
    except periodical_issues.SameIssue as exc:
        return _form_refusal(str(exc), {"id": exc.item_id, "title": exc.title})
    except ValueError as exc:
        return _form_refusal(str(exc))
    if not allowed:
        _raise_insufficient_role(request)
    if not item:
        return _form_refusal(i18n.gettext("This magazine is no longer here."))
    return Response(status_code=200, headers={"HX-Redirect": f"/item/{item_id}"})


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


def _issue_page(request: Request, **context):
    return request.app.state.templates.TemplateResponse(request, "periodical_issue.html", context)


@router.get("/periodicals/add")
async def add_issue_page(
    request: Request,
    publication: str = Query(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("periodicals")),
):
    """The form for an issue without a barcode. A wrong `publication` fills in nothing."""
    with get_db() as db:
        form = issue_form(db, publication_id=numbers.whole(publication, 1) or 0)
        locations = db.execute("SELECT * FROM locations_live ORDER BY sort_order, name").fetchall()
    return _issue_page(request, item=None, locations=locations, **form)


@router.get("/periodicals/issue/{item_id}")
async def edit_issue_page(
    request: Request,
    item_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("periodicals")),
):
    with get_db() as db:
        item = db.execute(
            "SELECT id, title, subtitle FROM items_live WHERE id = ? AND media_type = 'magazine'",
            (item_id,)).fetchone()
        if not item:
            return RedirectResponse(f"/item/{item_id}", status_code=303)
        issue = periodical_records.issue_of(db, item_id) or {"theme": item["subtitle"]}
        publications = _publication_options(db)
    return _issue_page(request, item=item, issue=issue, publications=publications, locations=[])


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
