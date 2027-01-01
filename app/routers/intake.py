"""Shelf-photo bulk intake: analyze a photo of spines, confirm rows into items."""

import logging
import os
import sqlite3
from typing import NamedTuple

import httpx
from fastapi import APIRouter, Depends, UploadFile, File
from pydantic import BaseModel, field_validator

from app import background, i18n
from app.i18n import N_
from app.auth import require_role
from app.features import require_feature
from app.config import (
    HTTP_TIMEOUT,
    LOW_RES_LONG_EDGE,
    MAX_INGEST_LONG_EDGE,
    MEDIA_TYPES,
    TILING_THRESHOLD,
    canonical_media_type,
)
from app.database import get_db, get_all_settings, get_setting
from app.services import cover_queue, covers, openlibrary, restore_report, tiling, title_lookup, vision
from app.services import isbn as isbn_svc
from app.services import isbn_holder
from app.services import authors as authors_svc
from app.services import national
from app.services import item_add, item_write, lists
from app.services import tags as tags_svc
from app.services.title_match import (
    another_of_the_series, ends_in_a_name, has_subtitle, key_numbers, name_one_volume,
    named_like_its_series,
    names, only_first_goes_on, record_names_another_volume, title_key, titles_agree,
    titles_match_exactly)
from app.services.item_write import ItemValueError, insert_item
from app.services.write_targets import UnknownLocationError, validated_location_id

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/intake",
    dependencies=[Depends(require_role("editor")), Depends(require_feature("intake"))],
)

MAX_PHOTO_DIMENSION = MAX_INGEST_LONG_EDGE  # sanity bound on client-reported pixels
_LOCATION_ERROR = N_("Selected location no longer exists — choose another location")

# Same five types cover enrichment treats as the book catalogue.
BOOK_SEARCH_MEDIA_TYPES = cover_queue.COVER_REQUEUE_MEDIA_TYPES


class PlanRequest(BaseModel):
    width: int
    height: int


@router.post("/plan")
async def plan_photo(payload: PlanRequest):
    """Pre-upload plan: downscale factor, tile grid, and cost estimates.

    The client sends only the photo dimensions; the grid geometry and the
    per-provider ingest caps stay server-side so no provider logic leaks
    into the UI. Cropping happens in the browser from these rects. The
    low-res judgement is computed here too, for the same reason -- the UI
    renders the flag, it never computes it.
    """
    w, h = payload.width, payload.height
    if not (0 < w <= MAX_PHOTO_DIMENSION and 0 < h <= MAX_PHOTO_DIMENSION):
        return {"ok": False, "message": i18n.gettext("Invalid photo dimensions")}

    with get_db() as db:
        settings = get_all_settings(db)
    if not settings.get("vision_provider"):
        return {"ok": False, "message": i18n.gettext("No vision provider configured")}

    cap = tiling.ingest_cap(settings)
    factor = tiling.downscale_factor(w, h, cap)
    tiles = tiling.compute_grid(w, h, cap)
    books = tiling.expected_books(w, h)
    preview_w, preview_h = tiling.scaled_dims(w, h, cap)
    needs_choice = factor >= TILING_THRESHOLD
    low_res = (not needs_choice) and max(w, h) < LOW_RES_LONG_EDGE
    return {
        "ok": True,
        "factor": round(factor, 2),
        "needs_choice": needs_choice,
        "low_res": low_res,
        "low_res_long_edge": LOW_RES_LONG_EDGE,
        "preview": {"w": preview_w, "h": preview_h},
        "tiles": [{"x": t.x, "y": t.y, "w": t.w, "h": t.h} for t in tiles],
        "grid": {"rows": max(t.row for t in tiles) + 1, "cols": max(t.col for t in tiles) + 1},
        "cost_as_is_usd": tiling.estimate_cost_usd([(w, h)], settings, books),
        "cost_tiled_usd": tiling.estimate_cost_usd(
            [(t.w, t.h) for t in tiles], settings, books),
    }


@router.post("/analyze")
async def analyze_photo(photos: list[UploadFile] = File(...)):
    """Run the configured vision provider over an uploaded shelf photo.

    One file is the normal path; multiple files are overlapping tiles of a
    single photo, cropped client-side in reading order (see /plan).
    """
    images: list[tuple[bytes, str]] = []
    parts: list[str] = []
    total_bytes = 0
    for photo in photos:
        mime = (photo.content_type or "").lower()
        if mime not in vision.ALLOWED_MIME:
            return {"ok": False, "message": i18n.gettext("Please upload a JPEG, PNG, or WebP photo")}
        image_bytes = await photo.read(vision.MAX_IMAGE_BYTES + 1)
        if len(image_bytes) > vision.MAX_IMAGE_BYTES:
            return {"ok": False, "message": i18n.gettext("Photo is too large (max 10 MB)")}
        if not image_bytes:
            return {"ok": False, "message": i18n.gettext("Empty upload")}
        # Stop reading further tiles the moment the combined budget is spent,
        # rather than reading every file first and checking at the end.
        total_bytes += len(image_bytes)
        if total_bytes > vision.MAX_TOTAL_INTAKE_BYTES:
            return {"ok": False, "message": i18n.gettext("This upload is too large to analyze (over 300 MB in total)")}
        images.append((image_bytes, mime))
        parts.append(f"{photo.filename or '-'} {mime} {len(image_bytes)} B")
    if not images:
        return {"ok": False, "message": i18n.gettext("Empty upload")}

    logger.info("Intake analyze: %d photo(s) — %s", len(parts), ", ".join(parts))

    with get_db() as db:
        settings = get_all_settings(db)

    try:
        books = await vision.detect_spines(images, settings)
    except vision.VisionError as e:
        return {"ok": False, "message": str(e)}

    if not books:
        return {"ok": False, "message": i18n.gettext("No books were recognized in this photo")}
    return {"ok": True, "books": books}


class IntakeBook(BaseModel):
    title: str
    authors: str | None = None
    isbn: str | None = None  # parsed and carried only — T6 wires the cascade
    media_type: str = "book"

    @field_validator("media_type")
    @classmethod
    def _known_media_type(cls, v):
        # Canonicalise before the membership test and return the canonical
        # value, so a stale intake plan holding a retired type validates and
        # every later step — the dupe guard included — sees one spelling.
        v = canonical_media_type(v)
        if v not in MEDIA_TYPES:
            raise ValueError(f"Unknown media_type: {v!r}")
        return v


class IntakeConfirm(BaseModel):
    books: list[IntakeBook]
    location_id: int | None = None
    owned: bool = True
    tags: list[str] = []


class _OtherBook(NamedTuple):
    """A wish, or an item in Trash, that holds a row's printed ISBN but seems to
    be another book."""
    id: int
    title: str  # with its separate subtitle
    in_trash: bool = False


def _seems_another_book(held, *, printed_beside: str, authors: str) -> bool:
    """Whether `held`, the item that holds a printed ISBN, is not the book that the
    row's title names. `_isbn_holder` says how the two are compared."""
    title, subtitle, series = held["title"], held["subtitle"], held["series_name"]
    full_title = names(title, subtitle)[-1]
    if (not titles_agree(printed_beside, title)
            or record_names_another_volume(printed_beside, title, subtitle)
            or another_of_the_series(printed_beside, full_title)):
        return True
    if only_first_goes_on(printed_beside, full_title, series):
        if ends_in_a_name(printed_beside, series) or (
                named_like_its_series(full_title, series)
                and not name_one_volume(printed_beside, full_title, series)):
            return True
        ours, theirs = ([a.name for a in authors_svc.parse(text)]
                        for text in (authors, held["authors"]))
        if ours and theirs and not any(authors_svc.matches(o, t) for o in ours for t in theirs):
            return True
    return False


def _isbn_holder(db, isbn13: str, media_type: str, *,
                 printed_beside: str | None, authors: str) -> int | _OtherBook | None:
    """The live item of this type stored under any form of the ISBN, if any.

    `printed_beside` is the row's title when the ISBN was printed on the book,
    and None when a lookup supplied it. Printed digits can be misread, so a
    wished book that the title does not name comes back as an `_OtherBook`,
    which must not be bought. The titles are compared as a catalogue record's
    are after the lookup, but more strictly, because a wish bought by mistake is
    worse than a question. Two different subtitles are two books. When only the
    row's title goes on ("Dune: House Atreides" for the wish "Dune"), it is another
    book if the authors differ. It is one too if the wish is named like its series
    and the two do not name the same volume.

    `authors` are the row's own, never a lookup's: that lookup used the doubted
    ISBN, so it would name the wish's author and change the answer between looks.
    """
    row = isbn_holder.live_item(db, isbn13, media_type)
    if row is None:
        return None
    if (printed_beside is None or media_type not in BOOK_SEARCH_MEDIA_TYPES
            or not lists.is_member(db, lists.WISHLIST, row["id"])):
        return row["id"]
    wish = db.execute(
        "SELECT title, subtitle, authors, series_name FROM items_live WHERE id = ?",
        (row["id"],)).fetchone()
    if _seems_another_book(wish, printed_beside=printed_beside, authors=authors):
        return _OtherBook(row["id"], names(wish["title"], wish["subtitle"])[-1])
    return row["id"]


def _other_book_in_trash(db, isbn13: str, media_type: str, *,
                         printed_beside: str, authors: str) -> _OtherBook | None:
    """The item in Trash that an add with this printed ISBN would bring back, when
    it seems to be another book than the one in the photo.

    Asked only when no lookup knew the ISBN: a catalogue that names the row's
    title for it is better evidence than the stored title, which may be edited.
    """
    if media_type not in BOOK_SEARCH_MEDIA_TYPES:
        return None
    held = item_write.trashed_holder(db, {"isbn": isbn13, "media_type": media_type})
    if held is None or not _seems_another_book(held, printed_beside=printed_beside, authors=authors):
        return None
    return _OtherBook(held["id"], names(held["title"], held["subtitle"])[-1], in_trash=True)


class _EditionInTrash(NamedTuple):
    """A skip because the library holds the book, while the edition in the photo is
    in Trash and stays there."""
    reason: str


class _TitleHolder(NamedTuple):
    """The live item a row's title found, and whether this row may buy it."""
    id: int
    may_buy: bool


def _title_holder(db, title: str, authors: str, media_type: str, printed_isbn13: str | None,
                  *, lookup_authors: str | None = None,
                  other_editions: bool = True) -> _TitleHolder | None:
    """The live item this row's title and authors name, if any, owned ones first.

    A book type needs one author in common, compared by `authors.matches` so
    an initial or either of two authors is enough (G22). When the row or the
    item has no author, the title alone finds the item, unless the item is
    stored under another ISBN than the printed one: that may be another book.
    A title alone could also be another book's wish, so it buys only when no
    other item of this type has the title.

    `lookup_authors` stands in for a book row with no author of its own. It
    can find an item under another ISBN, but it is only what a lookup made of
    the row, so it buys under the title-alone rule. Nor does it rule out an item
    by someone else that the title alone finds: that item gave a skip before the
    lookup, and must give the same one after it. `other_editions=False` ignores
    items stored under another ISBN than the printed one. It also lets the
    lookup's author rule an item out, as `title` is then the catalogue's.

    A film's year and a game's platform are not on the row, so any other type
    needs the same author text, and a row without one buys nothing.
    """
    is_book = media_type in BOOK_SEARCH_MEDIA_TYPES
    row_names = [a.name for a in authors_svc.parse(authors)] if is_book else []
    from_lookup = is_book and not row_names and bool(authors_svc.parse(lookup_authors))
    if from_lookup:
        authors = lookup_authors
        row_names = [a.name for a in authors_svc.parse(authors)]
    found = db.execute(
        "SELECT id, isbn, owned, IFNULL(authors, '') AS authors, "
        "IFNULL(authors, '') = ? COLLATE NOCASE AS same_text "
        "FROM items_live WHERE title = ? COLLATE NOCASE AND media_type = ? "
        "ORDER BY owned DESC, id",
        (authors, title, media_type),
    ).fetchall()

    def another_edition(item) -> bool:
        # A stored ISBN-10 is the same edition, and one that is not valid says nothing.
        stored = isbn_svc.canonical_isbn_pair(item["isbn"])
        return bool(printed_isbn13 and stored and stored[0] != printed_isbn13)

    if not is_book:
        item = next((i for i in found if i["same_text"]), None)
        return item and _TitleHolder(
            item["id"], bool(authors.strip()) and not another_edition(item))

    only_one = len(found) == 1
    candidates = [i for i in found if other_editions or not another_edition(i)]
    stored_names = {i["id"]: [a.name for a in authors_svc.parse(i["authors"])]
                    for i in candidates}
    matching = [
        i for i in candidates
        if (i["same_text"] and row_names)
        or any(authors_svc.matches(r, s) for r in row_names for s in stored_names[i["id"]])]
    if matching:
        item = min(matching, key=lambda i: (-i["owned"], -i["same_text"], i["id"]))
        return _TitleHolder(item["id"], not another_edition(item)
                            and (only_one or not from_lookup))
    for item in candidates:
        by_title_alone = (not (row_names and stored_names[item["id"]])
                          or (from_lookup and other_editions))
        if by_title_alone and not another_edition(item):
            return _TitleHolder(item["id"], only_one)
    return None


def _skip_reason(db, item_id: int, reason: str, *, firm: bool, owned: bool,
                 location_id: int | None) -> str:
    """Answer a row that `item_id` already holds, and say why it is skipped.

    `firm` is whether the match may buy a wished item: an ISBN printed on the
    book, or what `_title_holder` allows. Marking the wrong one owned is worse
    than a skip, so a doubtful match only skips. The caller holds the write
    lock, taken before the read that found the item.
    """
    if firm and item_add.answer_holder(db, item_id, owned=owned, location_id=location_id).bought:
        return i18n.gettext("was on your wishlist, now marked owned")
    return reason


def _answer_other_book(db, other: _OtherBook, title: str, authors: str, media_type: str, *,
                       lookup_authors: str | None, owned: bool,
                       location_id: int | None) -> str | _OtherBook:
    """Answer a row whose printed ISBN is that of `other`, as if none had been
    printed: the reason to skip it when its title and authors find an item, else
    `other`, and the person checks the row."""
    holder = _title_holder(db, title, authors, media_type, None, lookup_authors=lookup_authors)
    if holder is None:
        return other
    return _skip_reason(db, holder.id, i18n.gettext("already in library"), firm=holder.may_buy,
                        owned=owned, location_id=location_id)


def _answer_held(db, title: str, authors: str, media_type: str, printed_isbn13: str | None,
                 *, owned: bool, location_id: int | None,
                 lookup_authors: str | None = None) -> str | _EditionInTrash | _OtherBook | None:
    """Answer a row the library already holds, by printed ISBN or by title and
    authors, and return why it is skipped; None when neither finds an item. An
    `_OtherBook` when only the ISBN finds one, and it is a wish for another book. An
    `_EditionInTrash` when the title finds a live item and the printed ISBN one in
    Trash, unless that one seems to be another book.

    Asked before the lookups and again before each insert, and declared once so
    the two cannot drift. The second time, `lookup_authors` is what the lookup
    knows of a row whose author was not read. The title's reason comes first,
    but an ISBN whose item the title fits names the copy in the photo, so it
    says which item to answer. For the same reason a title match does not buy an
    item that is stored under another ISBN: it is another edition than the one
    in the photo.
    """
    by_isbn = (_isbn_holder(db, printed_isbn13, media_type, printed_beside=title, authors=authors)
               if printed_isbn13 else None)
    if isinstance(by_isbn, _OtherBook):
        return _answer_other_book(db, by_isbn, title, authors, media_type,
                                  lookup_authors=lookup_authors, owned=owned,
                                  location_id=location_id)
    in_trash = (item_write.trashed_holder(db, {"isbn": printed_isbn13, "media_type": media_type})
                if printed_isbn13 and by_isbn is None else None)
    if (in_trash and media_type in BOOK_SEARCH_MEDIA_TYPES
            and _seems_another_book(in_trash, printed_beside=title, authors=authors)):
        in_trash = None
    if in_trash:  # it knows the author of its title when the photo and the lookup do not
        lookup_authors = lookup_authors or in_trash["authors"]
    by_title = _title_holder(db, title, authors, media_type, printed_isbn13,
                             lookup_authors=lookup_authors)
    if by_isbn is None and by_title is None:
        return None
    reason = (i18n.gettext("already in library") if by_title is not None
              else i18n.gettext("ISBN already in library"))
    holder, firm = by_title if by_isbn is None else (by_isbn, True)
    answer = _skip_reason(db, holder, reason, firm=firm, owned=owned, location_id=location_id)
    if in_trash and answer == reason:
        return _EditionInTrash(i18n.gettext("already in library; this edition is in Trash"))
    return answer


def _answer_held_as_catalogued(
        db, title: str, catalogue_title: str, authors: str, media_type: str,
        printed_isbn13: str, *, lookup_authors: str | None, owned: bool,
        location_id: int | None) -> str | None:
    """`_answer_held` for a book about to be stored under the catalogue's title.

    `titles_agree` lets that differ from the title in the photo, so the book
    may be held under it. It also accepts one book of a series for the bare
    series title. So an item under another ISBN is no holder here. Neither is
    any item when the two titles carry different numbers (volume 3 is not the
    item called only "One Piece"), nor when only the photo's title has a
    subtitle: that may be the name of one book of the series.
    """
    if (media_type not in BOOK_SEARCH_MEDIA_TYPES or catalogue_title == title
            or key_numbers(title_key(catalogue_title)) != key_numbers(title_key(title))
            or (has_subtitle(title) and not has_subtitle(catalogue_title))):
        return None
    holder = _title_holder(db, catalogue_title, authors, media_type, printed_isbn13,
                           lookup_authors=lookup_authors, other_editions=False)
    return holder and _skip_reason(
        db, holder.id, i18n.gettext("already in library"), firm=holder.may_buy,
        owned=owned, location_id=location_id)


def _answer_lost_race(isbn13: str | None, title: str, authors: str, media_type: str, *,
                      printed: bool, lookup_authors: str | None, firm: bool, owned: bool,
                      location_id: int | None) -> str | _OtherBook | None:
    """Why an insert that raised `IntegrityError` is a skip, or None when no
    other item holds its ISBN and the error must propagate. An `_OtherBook` as
    in `_answer_held`, when the ISBN was `printed` on the book.

    Call it after the insert's own block has closed: that block's rollback
    removes the row's own partial write, which this would otherwise find and
    report as the rival (G85, G118).
    """
    if not isbn13:
        return None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        holder = _isbn_holder(db, isbn13, media_type, printed_beside=title if printed else None,
                              authors=authors)
        if holder is None:
            return None
        if isinstance(holder, _OtherBook):
            return _answer_other_book(db, holder, title, authors, media_type,
                                      lookup_authors=lookup_authors, owned=owned,
                                      location_id=location_id)
        return _skip_reason(db, holder, i18n.gettext("ISBN already in library"),
                            firm=firm, owned=owned, location_id=location_id)


def _not_added(title: str, answer: str | _EditionInTrash | _OtherBook) -> tuple[str, dict, None]:
    """What `_confirm_one` returns for a row that a held item answered."""
    if isinstance(answer, _OtherBook):
        return "to_check", {
            "title": title,
            "trashed" if answer.in_trash else "wish": {"id": answer.id, "title": answer.title},
        }, None
    if isinstance(answer, _EditionInTrash):
        return "skipped", {"title": title, "reason": answer.reason, "in_trash": True}, None
    return "skipped", {"title": title, "reason": answer}, None


async def _confirm_one(
    book: IntakeBook, client: httpx.AsyncClient, search_lang: str, preferred_marc: str,
    location_id: int | None, owned: bool, hc_token: str | None,
    google_api_key: str | None, creds: dict[str, str | None],
) -> tuple[str, dict, int | None]:
    """Resolve one confirmed row to an ``added``/``skipped``/``to_check`` entry.

    Returns (status, entry, item_id) where status is "added", "skipped" or
    "to_check" and item_id is the new row's id (None unless added). "to_check"
    is a row whose printed ISBN is that of a wish for another book, or of another
    book in Trash: nothing is written, and the person decides. Numbered steps below match the plan; step 2
    is deliberately left empty for T6's ISBN-first cascade.
    """
    title = book.title.strip()
    media_type = book.media_type
    has_authors = bool((book.authors or "").strip())
    # The client value is re-cleaned server-side — the review field is
    # editable and nothing about it is trusted.
    printed_isbn13 = vision.clean_isbn(book.isbn)
    refused_isbn13 = None  # the printed one, once 6b finds that it names another book

    # 1. What the library already holds, by printed ISBN and by title+authors.
    # It spares a held row the two paced outbound lookups below (steps 2 and
    # 3); a photo of thirty owned books would otherwise spend thirty provider
    # calls to learn nothing. It also decides a purchase: a firm match on a
    # wished item marks it owned here, so it reads under the write lock (G18).
    # **It decides nothing about inserting.** The lock is released before the
    # first lookup, since holding it across up to HTTP_TIMEOUT of network I/O
    # would stall every other writer, so the re-check inside the insert block
    # below is the guard that decides that. Do not collapse the two. A book row
    # with a printed ISBN but no author goes on to the lookup when the title's
    # item has another ISBN: only the lookup's author says whose book it is. A
    # row whose printed ISBN is that of a wish for another book ends here too,
    # without a lookup.
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        answer = _answer_held(db, title, book.authors or "", media_type, printed_isbn13,
                              owned=owned, location_id=location_id)
        if answer is not None:
            return _not_added(title, answer)

    # 2. A printed ISBN, if one survived re-validation, buys the full scan
    # cascade.
    if printed_isbn13:
        # Deferred import, the store.py precedent — the item routers never
        # import intake. Call through the module so tests can patch it.
        from app.routers import items_common

        metadata, hc_ids = None, {}
        try:
            # Trailing `_` = the rate-limited flag. Photo Intake's confirm step
            # has no scan card to render it on — deliberate, not an oversight.
            metadata, _, hc_ids, _ = await items_common._lookup_metadata(
                printed_isbn13, hc_token, client, google_api_key=google_api_key
            )
        except Exception:
            logger.warning("Intake: metadata lookup failed for ISBN %s", printed_isbn13)
            metadata, hc_ids = None, {}

        if metadata:
            # A volume in the catalogue's separate subtitle counts, its words do
            # not: "Outliers" with "Why Some People Succeed" is still the book in
            # the photo, and the printed digits are good evidence for it. The
            # Hardcover record that filled the gaps (`hc_ids`) is checked too, and
            # only for the volume: its title may be a translation.
            another_volume = next(
                (record for record in (metadata, hc_ids) if record.get("title")
                 and record_names_another_volume(title, record["title"], record.get("subtitle"))), None)
            if titles_agree(title, metadata.get("title")) and another_volume is None:
                found = metadata.get("authors")
                try:
                    with get_db() as db:
                        # G18, as at step 4-pre below: ask again under the lock
                        # that the insert uses, on the title in the photo and
                        # then on the one about to be stored.
                        db.execute("BEGIN IMMEDIATE")
                        answer = _answer_held(
                            db, title, book.authors or "", media_type, printed_isbn13,
                            owned=owned, location_id=location_id, lookup_authors=found)
                        if answer is None:
                            answer = _answer_held_as_catalogued(
                                db, title, metadata["title"], book.authors or "", media_type,
                                printed_isbn13, lookup_authors=found, owned=owned,
                                location_id=location_id)
                        if answer is None:
                            item_id = items_common._save_item(
                                metadata, printed_isbn13, media_type, location_id,
                                "photo_intake", hc_ids, owned=bool(owned), db=db)
                except sqlite3.IntegrityError:
                    # A location deleted after the boundary check can still
                    # raise the same FK exception; classify ISBN races before
                    # allowing the invariant failure to propagate.
                    answer = _answer_lost_race(
                        printed_isbn13, title, book.authors or "", media_type, printed=True,
                        lookup_authors=found, firm=True, owned=owned, location_id=location_id)
                    if answer is None:
                        raise
                if answer is not None:
                    return _not_added(title, answer)
                # Read the restore flag before item_id is used for anything
                # else. No cover guard needed here: this row's cover, if any,
                # comes off the cover queue below (confirm_books ->
                # _enrich_import_covers), and resolve_missing_cover already
                # skips a row that has one.
                restored = item_write.was_restored(item_id)
                # The catalogue's title is the record; the row's was the query.
                return "added", {
                    "title": metadata["title"], "id": item_id, "matched": True,
                    "lookup": "matched", "restored": restored}, item_id

            # 6b. The cascade resolved the identifier and it names a different
            # book or volume, so the identifier is known untrusted. Clear it rather than
            # merely declining to use it: resolve_missing_cover tries a stored
            # isbn first and reads its presence as trust, so a persisted one
            # would fetch the other book's cover in the background. Step 3 drops
            # any search answer that carries it, and that function never gives a
            # `photo_intake` item an ISBN, so it cannot come back later either.
            named = another_volume or metadata
            logger.warning(
                "Intake: printed ISBN %s names %r (%r), row says %r — discarding",
                printed_isbn13, named.get("title"), named.get("subtitle"), title)
            refused_isbn13, printed_isbn13 = printed_isbn13, None
        # 6a. Cascade miss or transport failure: nothing has contradicted the
        # printed digits, so they stay and seed the fallback INSERT below.

    # 3. Weak path, by media type. The book family is searched on Open Library
    # by title+author. A type with a *metadata* provider — DVD and video game,
    # per UPC_METADATA_PROVIDERS — is asked that provider for its one best
    # match, which is trusted only behind a strict exact-title guard. Anything
    # else (a CD, for want of a music provider) still gets a title-only insert
    # with no outbound call at all. `BOOK_SEARCH_MEDIA_TYPES` also aliases the
    # cover-queue hand-off at the bottom of `confirm_books`, which stays
    # book-only on purpose (G29) — widening this branch did not widen that.
    meta = {}
    # Three states, distinct from `matched`: "matched" (a provider answered and
    # we filed it), "declined" (a provider answered and the title guard refused
    # it, the lookup of the printed ISBN included), "not_attempted" (everything
    # else, a book search that only found other authors included). The template
    # holds the copy (G58).
    lookup = "declined" if refused_isbn13 else "not_attempted"
    # Set only on an accepted UPC_METADATA_PROVIDERS hit, below. Books keep
    # going through the cover queue (G29) — this is the disc/game path only.
    cover_url = None
    if media_type in BOOK_SEARCH_MEDIA_TYPES:
        # Enrich via Open Library field-scoped search. `find_book` applies the
        # author check and the title check, as for imports, and drops an answer
        # that carries the ISBN refused at 6b. ISBN, publisher, year and
        # language of an answer are of one edition. Among those that pass,
        # prefer an edition in the configured search language, so a translation
        # doesn't win just by ranking first.
        try:
            accepted, matches = await openlibrary.find_book(
                title, book.authors, client, lang=search_lang, refused_isbn13=refused_isbn13)
            preferred = [r for r in accepted if preferred_marc in (r.get("languages") or [])]
            if accepted:
                meta = (preferred or accepted)[0]
                # The row keeps its printed ISBN. Publisher, year and language of
                # the answer are of the edition with the answer's own ISBN.
                if printed_isbn13 and printed_isbn13 not in (
                        isbn_svc.canonical_isbn_pair(meta.get("isbn")) or ()):
                    meta = openlibrary.without_edition(meta)
            elif matches:
                lookup = "declined"
                logger.info(
                    "Intake: Open Library answered %r for row %r — none is usable, "
                    "filing title only", [r.get("title") for r in matches], title)
        except httpx.HTTPError:
            logger.debug("Intake metadata search failed for %r", title)
    elif media_type in title_lookup.UPC_METADATA_PROVIDERS:
        # One paced request per row; no credentials means no call at all. The
        # helper never raises and never hands back a list (G45, G66), so there
        # is nothing to catch here and no 500 to make.
        result = await title_lookup.lookup_by_title(
            title, media_type, client, creds=creds)
        if result.outcome == "rejected":
            # Named provider and row title only — never a URL. TMDb's v3 key
            # rides in `?api_key=`, and this logger carries no redaction
            # filter (G76).
            logger.warning(
                "Intake: %s rejected the configured credentials for %r — filing title only",
                result.provider, title)
        if result.found:
            candidate = result.payload
            # The helper asked with `limit=1`, so this is the provider's first
            # guess, not a record it vouches for — this guard is the only thing
            # between it and the database (G74). Strict on purpose: the book
            # guard `titles_agree` accepts 'Dune' for *Dune: Part Two*.
            if titles_match_exactly(title, candidate.get("title")):
                meta = candidate
                # The catalogue's title is the record; the row's was the query.
                title = candidate.get("title") or title
                cover_url = candidate.get("cover_url")
            else:
                lookup = "declined"
                logger.info(
                    "Intake: %s answered %r for row %r — title does not match, filing title only",
                    result.provider, candidate.get("title"), title)

    # Edition language: preferred-language match wins, else map the
    # chosen result's first language code, else unknown.
    language = None
    if meta:
        meta_langs = meta.get("languages") or []
        if preferred_marc in meta_langs:
            language = national.to_iso639_1(preferred_marc)
        elif meta_langs:
            language = national.to_iso639_1(meta_langs[0])

    # A surviving printed ISBN names the physical copy; Open Library's names
    # its best-known edition. The printed one wins. `isbn10` is no longer
    # tracked here — the funnel derives it from `isbn` on insert.
    isbn13 = None
    if printed_isbn13:
        isbn13 = printed_isbn13
    elif meta.get("isbn"):
        # A provider's (Open Library's) ISBN: pre-cleaned, dropped on a bad
        # check digit rather than refused (#54) — this is a weak-path hint,
        # not a value the user typed.
        pair = isbn_svc.canonical_isbn_pair(meta["isbn"])
        if pair is None:
            logger.info(
                "Intake: Open Library ISBN %r for %r is not a valid ISBN — not stored",
                meta["isbn"], title,
            )
        else:
            isbn13 = pair[0]

    # An ISBN the lookup supplied is firm only when it found this very book. With
    # no authors read it accepts any book of this title, and the title rule
    # also admits another form of the title. Strict on purpose: `titles_agree`
    # accepts *Dune: Part Two* for 'Dune'.
    isbn_is_firm = bool(printed_isbn13) or (
        has_authors and titles_match_exactly(book.title, meta.get("title")))

    try:
        with get_db() as db:
            # G18. The write lock is taken here, as the block's *first* statement,
            # above every guard query below. get_db() hands back sqlite3's deferred
            # isolation, which opens no transaction for a bare SELECT — without
            # this line the lock would be taken at the INSERT and a rival writer
            # could commit the same row in between, which is exactly what the three
            # guards below exist to prevent. Nothing that opens a second connection
            # or writes a log record may run inside this block: it would wait out
            # SQLite's 5s busy timeout against the lock this block holds and fail
            # (G3). That is why step 1 stays above the lookups and why the cover
            # download at 5b stays below the block.
            db.execute("BEGIN IMMEDIATE")

            # 4-pre. Step 1 released its lock before the lookups. Re-run its reads
            # here, unconditionally, on the row's own *read* title — a rival that
            # committed during the lookup window is visible to these queries and
            # was not visible to those. This is the guard that decides. A book row
            # without an author now has the accepted answer's, if there is one.
            answer = _answer_held(db, book.title.strip(), book.authors or "", media_type,
                                  printed_isbn13, owned=owned, location_id=location_id,
                                  lookup_authors=meta.get("authors"))
            if answer is not None:
                return _not_added(book.title.strip(), answer)

            # 4a. The dupe check at step 1 ran on the row's *read* title. A lookup
            # that resolved 'SPIDER-MAN 2' to *Marvel's Spider-Man 2* has moved the
            # target, so re-run it on the resolved title before inserting. Scoped
            # to title + media_type, not authors: the provider does not supply the
            # row's authors, which is also why this match never buys a wished item.
            # Skipped when nothing moved, where it would repeat 4-pre.
            if title != book.title.strip():
                resolved_dupe = db.execute(
                    "SELECT id FROM items_live WHERE title = ? COLLATE NOCASE AND media_type = ?",
                    (title, media_type),
                ).fetchone()
                if resolved_dupe:
                    return _not_added(title, i18n.gettext("already in library"))

            # 4. ISBN dupe check, scoped to media type.
            if isbn13:
                holder = _isbn_holder(
                    db, isbn13, media_type,
                    printed_beside=book.title.strip() if printed_isbn13 else None,
                    authors=book.authors or "")
                if isinstance(holder, _OtherBook):
                    return _not_added(title, _answer_other_book(
                        db, holder, book.title.strip(), book.authors or "", media_type,
                        lookup_authors=meta.get("authors"), owned=owned, location_id=location_id))
                if holder is not None:
                    return _not_added(title, _skip_reason(
                        db, holder, i18n.gettext("ISBN already in library"),
                        firm=isbn_is_firm, owned=owned, location_id=location_id))

            # 4b. No live item holds the ISBN, so the insert would bring back one
            # from Trash. Nothing but the printed digits speaks for it here.
            if printed_isbn13:
                other = _other_book_in_trash(
                    db, printed_isbn13, media_type,
                    printed_beside=book.title.strip(), authors=book.authors or "")
                if other is not None:
                    return _not_added(title, _answer_other_book(
                        db, other, book.title.strip(), book.authors or "", media_type,
                        lookup_authors=meta.get("authors"), owned=owned, location_id=location_id))

            # 5. Insert.
            item_id = insert_item(
                db,
                # The same rule for an item in Trash: a doubtful match does not
                # restore one. The refusal says the item is in Trash.
                restore_trashed=isbn_is_firm,
                title=title,
                authors=book.authors or meta.get("authors"),
                isbn=isbn13,
                media_type=media_type,
                publisher=meta.get("publisher"),
                publish_year=meta.get("publish_year"),
                page_count=meta.get("page_count"),
                # Absent from Open Library's weak-path result, so the book path
                # is unchanged; a TMDb or IGDB hit carries both. `authors` keeps
                # the row's own value above — IGDB's `developer` is not an
                # author — and `platform` is not written at all: `_parse_game`
                # answers `platform_names`, IGDB's own names, which is not the
                # `game_platforms` slug vocabulary the item edit page validates
                # against (G57).
                description=meta.get("description"),
                series_name=meta.get("series_name"),
                location_id=location_id,
                owned=int(owned),
                wishlisted=not owned,
                source="photo_intake",
                language=language,
            )
            # insert_item() reads lastrowid inside the connection's scope (G16).
    except sqlite3.IntegrityError:
        # A location deleted after the boundary check can still fail the FK
        # invariant here; an ISBN race is classified separately. The block has
        # closed, so what the insert wrote is gone.
        answer = _answer_lost_race(
            isbn13, book.title.strip(), book.authors or "", media_type,
            printed=bool(printed_isbn13), lookup_authors=meta.get("authors"),
            firm=isbn_is_firm, owned=owned, location_id=location_id)
        if answer is None:
            raise
        return _not_added(title, answer)

    # Read the restore flag before item_id is used for anything else.
    restored = item_write.was_restored(item_id)

    # 5b. A disc/game hit's cover downloads directly, on the batch's own
    # client (G29 — this stays off the book cover-queue hand-off; a book's
    # `meta` may also carry a cover_url, but `cover_url` above is only ever
    # set on the UPC_METADATA_PROVIDERS branch). None is a normal outcome —
    # allowlist reject or failed fetch — and changes nothing else about the
    # row (G11: covers._download_to_item re-validates the post-redirect URL).
    # Cover kept: skip the download entirely on a restored row that already
    # has one — a skipped download is also a skipped outbound call for a
    # cover we would then discard (claude-R8).
    if cover_url and not restore_report.keeps_stored_cover(item_id):
        cover_path = await covers._download_to_item(item_id, cover_url, client)
        if cover_path:
            with get_db() as db:
                covers.set_item_cover(db, item_id, cover_path, touch=False)

    if meta:
        lookup = "matched"
    return "added", {
        "title": title, "id": item_id, "matched": bool(meta), "lookup": lookup,
        "restored": restored}, item_id


@router.post("/confirm")
async def confirm_books(payload: IntakeConfirm):
    """Insert confirmed candidates as items via the normal metadata pipeline."""
    try:
        with get_db() as db:
            location_id = validated_location_id(db, payload.location_id)
    except UnknownLocationError:
        return {"ok": False, "message": i18n.gettext(_LOCATION_ERROR)}

    added, skipped, to_check = [], [], []
    new_item_ids: list[int] = []

    with get_db() as db:
        search_lang = get_setting(db, "metadata_search_lang") or "en"
        # get_setting, never get_all_settings — the latter drops env-only keys (G15).
        hc_token = get_setting(db, "hardcover_token") or None
        google_api_key = get_setting(db, "google_books_api_key") or None
        # The metadata providers a typed disc or game row is looked up
        # against. Read here, once per confirm, never inside the row loop —
        # and `get_setting` per key, because all three can be env-only.
        creds = {
            "tmdb_api_key": get_setting(db, "tmdb_api_key") or None,
            "igdb_client_id": get_setting(db, "igdb_client_id") or None,
            "igdb_client_secret": get_setting(db, "igdb_client_secret") or None,
        }
    preferred_marc = national.iso_to_marc(search_lang)

    with tags_svc.default_tags(";".join(payload.tags)):
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            for row, book in enumerate(payload.books):
                title = book.title.strip()
                if not title:
                    continue

                try:
                    status, entry, item_id = await _confirm_one(
                        book, client, search_lang, preferred_marc, location_id,
                        payload.owned, hc_token, google_api_key, creds)
                except ItemValueError as e:
                    # A stale location is caught by the boundary check above and
                    # never reaches here; this guards a field _confirm_one has
                    # not yet boundary-checked (G47 — see the forced-raise pin).
                    skipped.append({"title": title, "reason": str(e)})
                    continue
                if status == "added":
                    added.append(entry)
                    new_item_ids.append(item_id)
                elif status == "to_check":
                    # By its place: two rows can have one title.
                    to_check.append({"row": row, **entry})
                else:
                    skipped.append(entry)

    if new_item_ids and not os.environ.get("SHELF_DISABLE_COVER_ENRICH"):
        from app.routers import items_common
        background.spawn(items_common._enrich_import_covers(new_item_ids))

    return {"ok": True, "added": added, "skipped": skipped, "to_check": to_check}
