"""Book picked, product not found: review a different lookup on the same card."""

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
    """Called only for a genuine Book miss. Keep the original manual form intact."""
    context = response.context
    if raw != context["isbn"] or not retail_book.retailer_code(raw) or mode not in ("add", "wishlist"):
        return response
    scan = retail_review.Scan(raw, mode, location_id if location_id and location_id > 0 else None,
                              tags, reading_status, **(shelf or {}))
    return request.app.state.templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {**context, **(card or {}), "retail_ticket": retail_review.sign(request, scan)},
        headers={"Cache-Control": "no-store"})


def _panel(request, stage, *, expires=None, **values):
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
            return refused(request) if stage == "conflict" else _panel(request, "stale")
    return response


def _inspect(db, request, scan, number, expires, *, filing=False):
    """Only live titles may be displayed. A physical conflict just prevents filing."""
    if retail_review.expired(expires) or not retail_review.available(db, request, scan, filing=filing):
        return None, "stale"
    try:
        review = retail_book.review(db, scanned=scan.raw, isbn=number)
    except ValueError:
        return None, "isbn"
    if review.matches:
        return review, "held"
    if retail_review.reserved(db, review, number):
        return review, "reserved"
    return review, None


def _notice(result):
    return {"search_status": scan_outcome.not_found_status(result),
            "search_provider": scan_outcome.provider_label(result)}


def _choices(result):
    """An ISBN from another edition must not follow the selected work."""
    if not result.found:
        return []
    choices = []
    for book in result.payload or []:
        title = book.get("work_title_with_subtitle") or book.get("title")
        # Open Library lists the ISBN record's bare name first and its
        # fullest name last. A shared bare name cannot identify a volume.
        if book.get("isbn_titles"):
            book = {**book, "isbn_titles": book["isbn_titles"][-1:]}
        answer = openlibrary.answer_for(title, book)
        if answer:
            number = retail_book.standard_isbn(answer.get("isbn")) or ""
            choices.append(retail_review.draft({**answer, "title": title}, number=number))
    return choices


@router.post("/review")
async def preview(request: Request, ticket: str = Form(""), step: str = Form(""),
                  _=Depends(require_role("editor"))):
    receipt = retail_review.read(request, ticket, confirming=False)
    if receipt is None:
        return _panel(request, "stale")
    scan, _, expires = receipt
    if scan.shelf_fill and not features.feature_enabled("shelf_fill"):
        return _panel(request, "stale")
    form = await request.form()
    if (step not in {"start", "title", "isbn", "choose", "edit", "check"}
            or any(not isinstance(value, str) or len(value) > retail_review.MAX_TOKEN
                   for _, value in form.multi_items())):
        return _panel(request, "stale")
    ctx = {"ticket": ticket, "scan": scan, "expires": expires}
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
    if problem == "stale":
        return _panel(request, "stale")
    if step == "check":
        if not problem:
            try:
                retail_review.fields(edition)
            except ValueError as exc:
                problem = str(exc)
        if not problem:
            signed = retail_review.sign(request, scan, edition=edition, expires=expires)
            if signed:
                return _panel(request, "confirm", **ctx, edition=edition, confirmation=signed)
            problem = "invalid"
        return _panel(request, "edit", **ctx, edition=edition, problem=problem, review=review)
    if problem or step == "start":
        return _panel(request, "search", **ctx, problem=problem, review=review, number=number)
    if step == "title":
        if not query or len(query) > 300:
            return _panel(request, "search", **ctx, problem="title")
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            result = await openlibrary.search_books(query, client, limit=10, lang=lang)
        choices = _choices(result)
        with get_db() as db:
            db.execute("BEGIN")
            review, problem = _inspect(db, request, scan, "", expires)
        if problem == "stale":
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
        metadata, _, _, result = await items_common._lookup_metadata(
            review.isbn, hc, client, google_api_key=google, preview=True)
    with get_db() as db:
        db.execute("BEGIN")
        review, problem = _inspect(db, request, scan, number, expires)
    if problem == "stale":
        return _panel(request, "stale")
    if problem:
        return _panel(request, "search", **ctx, problem=problem, review=review)
    if result.found and metadata:
        found = retail_review.draft({**metadata, "title": retail_review.full_title(metadata)}, number=number)
        if step == "isbn":
            edition = found
        elif not retail_review.agrees(edition, found):
            return _panel(request, "edit", **ctx, edition={**edition, "isbn": ""}, problem="different")
        else:
            # Keep the selected name. Edition details take precedence over
            # a work's first publication year and its list of publishers.
            edition = {key: value or edition[key] for key, value in found.items()} | {"title": edition["title"]}
    elif step == "isbn":
        return _panel(request, "search", **ctx, number=number, missed=True, **_notice(result))
    return _panel(request, "edit", **ctx, edition=edition, missed=not result.found, **_notice(result))


def refused(request, code=""):
    return request.app.state.templates.TemplateResponse(
        request, "fragments/scan_result.html", {"status": "error", "isbn": code,
        "message": i18n.gettext("This review is no longer available. Scan the book again.")})


async def file_book(request, scan, edition, expires):
    """Only after explicit confirmation. No network or rendering under the lock."""
    try:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            review, problem = _inspect(db, request, scan, edition["isbn"], expires, filing=True)
            if not problem:
                ownership = {"owned": 0, "wishlisted": True} if scan.mode == "wishlist" else {}
                with tags.default_tags(scan.tags), item_write.default_reading_status(scan.reading_status):
                    item_id = item_write.insert_item(
                        db, **retail_review.fields(edition), **ownership, restore_trashed=False, source="manual",
                        media_type="book", location_id=scan.location_id, isbn=review.isbn, upc=review.upc)
                copy_id = retail_review.unplaced_copy(db, scan, item_id) if scan.shelf_fill else None
    except (item_write.ItemValueError, sqlite3.IntegrityError):
        # Roll back before answering, even on a post-insert validation failure.
        return refused(request, scan.raw)
    if problem in ("held", "reserved"):
        return _panel(request, "conflict", scan=scan, expires=expires, review=review, problem=problem)
    if problem:
        return refused(request, scan.raw)
    status = "wishlisted" if scan.mode == "wishlist" else "added"
    items_common._log_scan(scan.raw, "book", status, item_id, scan.mode)
    return request.app.state.templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": status, "item_id": item_id, "title": edition["title"], "authors": edition["authors"],
         "isbn": scan.raw, "media_type": "book", "media_type_label": i18n.gettext("Book"),
         "source": "manual", "retail_copy": copy_id})


@router.post("/confirm")
async def confirm(request: Request, ticket: str = Form(""), confirm_book: str = Form(""),
                  _=Depends(require_role("editor"))):
    receipt = retail_review.read(request, ticket, confirming=True)
    if receipt is None or confirm_book != "yes" or receipt[0].shelf_fill:
        return refused(request)
    return await file_book(request, *receipt)
