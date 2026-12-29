"""Book picked, product not found: review a different lookup on the same card."""

from dataclasses import replace
import sqlite3

import httpx
from fastapi import APIRouter, Depends, Form, Request

from app import features, i18n
from app.auth import require_role
from app.config import HTTP_TIMEOUT, MEDIA_TYPES
from app.database import get_db, get_setting
from app.routers import items_common
from app.services import item_write, openlibrary, retail_book, retail_review, scan_outcome, tags

router = APIRouter(prefix="/api/books/retail")


def offer(request, response, raw, mode, location_id, tags, reading_status, *, shelf=None, card=None):
    """A genuine miss grants review. A product warning grants only acknowledgement."""
    context = response.context
    if raw != context["isbn"] or not retail_book.retailer_code(raw) or mode not in ("add", "wishlist"):
        return response
    scan = retail_review.Scan(raw, mode, location_id if location_id and location_id > 0 else None,
                              tags, reading_status)
    if context.get("retail_warning_status"):
        if shelf is not None:
            scan = replace(scan, **shelf)
        receipt = retail_review.sign_warning(request, scan, context["retail_warning_status"])
        if not receipt:
            return response
        grant = {"retail_warning_receipt": receipt}
    elif context.get("retail_miss"):
        if shelf is None:
            ticket = retail_review.sign(request, scan)
        else:
            # Shelf Fill wraps the same miss before returning the card.
            first = retail_review.read(request, context.get("retail_ticket", ""), confirming=False)
            ticket = (retail_review.sign(request, replace(scan, **shelf), expires=first[2])
                      if first and first[0] == scan else None)
        grant = {"retail_ticket": ticket}
    else:
        return response
    return request.app.state.templates.TemplateResponse(
        request, "fragments/scan_result.html", {**context, **(card or {}), **grant},
        headers={"Cache-Control": "no-store"})


def _opener(request, ticket=None):
    return request.app.state.templates.TemplateResponse(
        request, "fragments/retail_open.html", {"retail_ticket": ticket} if ticket else {},
        headers={"Cache-Control": "no-store"})


def _warning_live(request, scan, expires):
    try:
        if retail_review.expired(expires) or (scan.shelf_fill and not features.feature_enabled("shelf_fill")):
            return False
        with get_db() as db:
            db.execute("BEGIN")
            valid = retail_review.available(db, request, scan)
    except sqlite3.Error:
        return False
    return valid and not retail_review.expired(expires)


@router.post("/acknowledge")
async def acknowledge(request: Request, _=Depends(require_role("editor"))):
    """Exchange only. Opening review still needs a separate, deliberate press."""
    form = await request.form()
    if len(form.multi_items()) != 2 or form.get("acknowledge") != "yes":
        return _opener(request)
    receipt = retail_review.read_warning(request, form.get("receipt"))
    if receipt is None:
        return _opener(request)
    scan, expires = receipt
    sessions = [str(scan.session_id)] if scan.session_id is not None else []
    if request.headers.getlist("x-shelf-fill-session") != sessions or not _warning_live(request, scan, expires):
        return _opener(request)
    ticket = retail_review.sign(request, scan, expires=expires)
    if not ticket:
        return _opener(request)
    response = _opener(request, ticket)
    # As for a preview, render outside the transaction, then check a fresh snapshot.
    return response if _warning_live(request, scan, expires) else _opener(request)


def _stale(request, edit_ticket=None):
    response = _panel(request, "stale")
    # Even drawing the refusal can outlast a permission or shelf change.
    if edit_ticket and retail_review.expired_editor(request, edit_ticket):
        response.headers["X-Shelf-Retail-Expired"] = "1"
    return response


def _panel(request, stage, *, expires=None, checking=False, **values):
    if "edition" in values:
        # The card names the edition in full. Only the separate fields are
        # editable, echoed by Edit or included in the signed confirmation.
        details = values["edition"]
        values["details"] = details
        values["edition"] = {**details, "title": retail_review.full_title(details)}
    response = request.app.state.templates.TemplateResponse(
        request, "fragments/retail_book.html", {"stage": stage, "types": MEDIA_TYPES, **values},
        headers={"Cache-Control": "no-store"})
    if "scan" in values:
        # Rendering can read library context too. The original deadline and
        # access must still hold when the panel is ready to send.
        with get_db() as db:
            db.execute("BEGIN")
            valid = retail_review.available(db, request, values["scan"])
        if not valid or expires is None or retail_review.expired(expires):
            if stage == "conflict":
                return refused(request)
            return _stale(request, values.get("ticket") if checking and valid else None)
    return response


def _inspect(db, request, scan, number, expires, *, filing=False):
    """Only live titles may be displayed. A physical conflict just prevents filing."""
    if retail_review.expired(expires):
        return None, "expired"
    if not retail_review.available(db, request, scan, filing=filing):
        return None, "stale"
    try:
        review = retail_book.review(db, scanned=scan.raw, isbn=number)
    except ValueError:
        return None, "isbn"
    if review.matches and (scan.picker != "book" or scan.mode != "add"):
        return review, "held"
    return review, retail_review.conflict(db, review, number)


def _notice(result):
    return {"search_status": scan_outcome.not_found_status(result),
            "search_provider": scan_outcome.provider_label(result)}


def _choices(result):
    """An ISBN from another edition must not follow the selected work."""
    if not result.found:
        return []
    choices = []
    for book in result.payload or []:
        choice = retail_review.search_choice(book)
        if choice:
            choices.append(choice)
    return choices


@router.post("/review")
async def preview(request: Request, ticket: str = Form(""), step: str = Form(""),
                  _=Depends(require_role("editor"))):
    form = await request.form()
    if (step not in {"start", "title", "isbn", "choose", "edit", "check"}
            or len(form.getlist("step")) != 1 or len(form.getlist("ticket")) != 1
            or any(not isinstance(value, str) or len(value) > retail_review.MAX_TOKEN
                   for _, value in form.multi_items())):
        return _panel(request, "stale")
    checking = step == "check" and "title" in form
    receipt = retail_review.read(request, ticket, confirming=False)
    if receipt is None:
        return _stale(request, ticket if checking else None)
    scan, _, expires = receipt
    if scan.shelf_fill and not features.feature_enabled("shelf_fill"):
        return _panel(request, "stale")
    ctx = {"ticket": ticket, "scan": scan, "expires": expires, "checking": checking}
    number = form.get("isbn", "").strip()
    query = form.get("query", "").strip()
    edition = retail_review.draft(form, number=number)
    if step == "edit":
        # Back from the final read-only summary. No second lookup.
        with get_db() as db:
            db.execute("BEGIN")
            valid = not retail_review.expired(expires) and retail_review.available(db, request, scan)
        return _panel(request, "edit", **ctx, edition=edition) if valid else _panel(request, "stale")

    with get_db() as db:
        db.execute("BEGIN")
        review, problem = _inspect(db, request, scan, number, expires)
        if not problem and step == "title":
            lang = get_setting(db, "metadata_search_lang") or "en"
        if not problem and step in ("isbn", "choose") and review.isbn:
            hc = get_setting(db, "hardcover_token") or None
            google = get_setting(db, "google_books_api_key") or None
        if not problem and step == "check" and scan.location_id:
            ctx["location"] = db.execute("SELECT name FROM locations_live WHERE id = ?",
                                         (scan.location_id,)).fetchone()[0]
    if problem == "expired":
        return _stale(request, ticket if checking else None)
    if problem == "stale":
        return _panel(request, "stale")
    if step == "check":
        if not problem:
            try:
                retail_review.fields(edition)
            except ValueError as exc:
                problem = str(exc)
        if not problem:
            noted = retail_review.with_notes(scan, review)
            signed = retail_review.sign(request, noted, edition=edition, expires=expires)
            if signed:
                return _panel(request, "confirm", **ctx, edition=edition, confirmation=signed, review=review)
            problem = "invalid"
        return _panel(request, "edit", **ctx, edition=edition, problem=problem, review=review)
    if problem or step == "start":
        return _panel(request, "search", **ctx, problem=problem, review=review, number=number)
    if step == "title":
        if not query or len(query) > 300:
            return _panel(request, "search", **ctx, problem="title")
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            if retail_review.expired(expires):
                return _panel(request, "stale")
            result = await openlibrary.search_books(query, client, limit=10, lang=lang)
        choices = _choices(result)
        with get_db() as db:
            db.execute("BEGIN")
            review, problem = _inspect(db, request, scan, "", expires)
        if problem in ("stale", "expired"):
            return _panel(request, "stale")
        if problem:
            return _panel(request, "search", **ctx, problem=problem, review=review)
        return _panel(request, "search", **ctx, choices=choices, query=query, **_notice(result))

    if not review.isbn:
        if step == "choose" and edition["title"]:
            return _panel(request, "edit", **ctx, edition=edition)
        return _panel(request, "search", **ctx, problem="isbn")
    # Both ISBN input and a chosen title use the existing configured cascade.
    # No provider identity or cover is attached to a user-corrected edition.
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        if retail_review.expired(expires):
            return _panel(request, "stale")
        metadata, _, _, result = await items_common._lookup_metadata(
            review.isbn, hc, client, google_api_key=google, preview=True)
    with get_db() as db:
        db.execute("BEGIN")
        review, problem = _inspect(db, request, scan, number, expires)
    if problem in ("stale", "expired"):
        return _panel(request, "stale")
    if problem:
        return _panel(request, "search", **ctx, problem=problem, review=review)
    if result.found and metadata:
        found = retail_review.draft(metadata, number=number)
        if step == "isbn":
            edition = found
        elif retail_review.review_edition(edition, found) is False:
            return _panel(request, "edit", **ctx, edition={**edition, "isbn": ""}, problem="different")
        else:
            selected_name = retail_review.full_title(edition)
            found_name = retail_review.full_title(found)
            if selected_name != found_name:
                ctx.update(selected_name=selected_name, found_name=found_name)
            edition = retail_review.merge_details(edition, found)
    elif step == "isbn":
        return _panel(request, "search", **ctx, number=number, missed=True, **_notice(result))
    return _panel(request, "edit", **ctx, edition=edition, missed=not result.found, **_notice(result))


def refused(request):
    return request.app.state.templates.TemplateResponse(
        request, "fragments/scan_result.html", {"status": "error", "isbn": "",
        "message": i18n.gettext("This review is no longer available. Scan the book again.")})


async def file_book(request, scan, edition, expires):
    """Only after explicit confirmation. No network or rendering under the lock."""
    try:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            review, problem = _inspect(db, request, scan, edition["isbn"], expires, filing=True)
            if not problem and retail_review.with_notes(scan, review) != scan:
                problem = "stale"
            if not problem:
                ownership = {"owned": 0, "wishlisted": True} if scan.mode == "wishlist" else {}
                with tags.default_tags(scan.tags), item_write.default_reading_status(scan.reading_status):
                    fields = retail_review.fields(edition)
                    # The holder census under this lock can outlast the receipt too.
                    if retail_review.expired(expires):
                        problem = "stale"
                    else:
                        item_id = item_write.insert_item(
                            db, **fields, **ownership, restore_trashed=False, source="manual",
                            media_type="book", location_id=scan.location_id, isbn=review.isbn, upc=review.upc)
                        copy_id = retail_review.unplaced_copy(db, scan, item_id) if scan.shelf_fill else None
    except (item_write.ItemValueError, sqlite3.IntegrityError):
        # Roll back before answering, even on a post-insert validation failure.
        return refused(request)
    if problem in ("held", "reserved"):
        return _panel(request, "conflict", scan=scan, expires=expires, review=review, problem=problem)
    if problem:
        return refused(request)
    status = "wishlisted" if scan.mode == "wishlist" else "added"
    items_common._log_scan(scan.raw, "book", status, item_id, scan.mode)
    return request.app.state.templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": status, "item_id": item_id, "title": retail_review.full_title(edition), "authors": edition["authors"],
         "isbn": scan.raw, "media_type": "book", "media_type_label": i18n.gettext("Book"),
         "source": "manual", "retail_copy": copy_id})


async def confirmation(request, ticket, confirm_book, *, shelf_fill):
    """One deliberate confirmation of one edition on the intended route."""
    form = await request.form()
    if confirm_book != "yes" or form.getlist("confirm_book") != ["yes"] or form.getlist("ticket") != [ticket]:
        return None
    receipt = retail_review.read(request, ticket, confirming=True)
    return receipt if receipt and receipt[0].shelf_fill is shelf_fill else None


@router.post("/confirm")
async def confirm(request: Request, ticket: str = Form(""), confirm_book: str = Form(""),
                  _=Depends(require_role("editor"))):
    receipt = await confirmation(request, ticket, confirm_book, shelf_fill=False)
    if receipt is None:
        return refused(request)
    return await file_book(request, *receipt)
