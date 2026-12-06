"""Series completion tracking. See .devdocs/archive/completed/SERIES_TRACKING.md.

/series groups the library by series_name with local gap inference;
/api/series/check consults Hardcover for the full series so missing volumes
can be added to the wishlist via the existing add-to-shelf endpoint.
"""
import json
import logging
import math

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app import household, i18n
from app.auth import require_role
from app.features import feature_enabled, require_feature
from app.config import BOOK_MEDIA_TYPES
from app.database import gc_orphaned_series_meta, get_db, get_setting
from app.routers import items_common
from app.services import lists
from app.services import buy_links, hardcover, series_completeness
from app.services.series_list import find_gaps, series_list  # noqa: F401  find_gaps re-exported: pages.py:28, tests/test_series.py:8

logger = logging.getLogger(__name__)

router = APIRouter()

# Longest accepted series name. Matches the CSV importer's _CSV_MAX_TEXT
# (app/routers/items.py) — the column's only other length guard — rather than
# introducing a second, different limit for the same field.
MAX_SERIES_NAME = 1000

# Media types that can belong to a series. Keep this derived from the canonical
# config declaration so new book-family types cannot silently disappear here.
UNASSIGNED_MEDIA_TYPES = tuple(sorted(BOOK_MEDIA_TYPES))
# The media types Hardcover knows about. A series is book-family when at least
# one live item in it has one of these types; only such a series is checked or
# watched against Hardcover (#263). A game franchise is not.
BOOK_FAMILY_TYPES = tuple(sorted(BOOK_MEDIA_TYPES))
_BOOK_FAMILY_IN = "(" + ", ".join("?" * len(BOOK_FAMILY_TYPES)) + ")"
# Covers shown in the Unassigned strip; the heading always shows the true total.
UNASSIGNED_STRIP_CAP = 12


def _is_book_family(db, name: str) -> bool:
    """Whether any live item in series `name` is a book type (#263).

    Matches the series the way the check and watch routes read it
    (`COLLATE NOCASE`, no TRIM), so the guard and the read agree on what
    "this series" is.
    """
    return bool(db.execute(
        "SELECT EXISTS(SELECT 1 FROM items_live WHERE series_name = ? COLLATE NOCASE "
        f"AND media_type IN {_BOOK_FAMILY_IN})",
        (name, *BOOK_FAMILY_TYPES),
    ).fetchone()[0])


def _all_series_names(db) -> list[str]:
    """Every live series name, one per case-folded group. rename's merge
    warning reads this, so it is never narrowed by a search."""
    return [r[0] for r in db.execute(
        "SELECT series_name FROM items_live "
        "WHERE series_name IS NOT NULL AND TRIM(series_name) != '' "
        "GROUP BY series_name COLLATE NOCASE ORDER BY series_name COLLATE NOCASE"
    ).fetchall()]


@router.get("/series")
async def series_page(request: Request, q: str = "", _=Depends(require_role("viewer")),
                      __=Depends(require_feature("series"))):
    templates = request.app.state.templates
    q = q.strip()[:MAX_SERIES_NAME]
    unassigned_total = 0
    unassigned_items: list[dict] = []
    with get_db() as db:
        series = series_list(db, q=q or None)
        series_names = _all_series_names(db) if q else [s["name"] for s in series]
        has_hardcover = bool(get_setting(db, "hardcover_token"))
        if not q:
            _unassigned_where = (
                "(series_name IS NULL OR TRIM(series_name) = '') "
                f"AND media_type IN ({','.join('?' * len(UNASSIGNED_MEDIA_TYPES))})"
            )
            unassigned_total = db.execute(
                f"SELECT COUNT(*) FROM items_live WHERE {_unassigned_where}",
                UNASSIGNED_MEDIA_TYPES,
            ).fetchone()[0]
            unassigned_items = [dict(r) for r in db.execute(
                "SELECT id, title, authors, cover_path, series_name, series_position, "
                f"series_label, owned, reading_status, {lists.WISHLISTED_SQL} AS wishlisted "
                f"FROM items_live i WHERE {_unassigned_where} "
                "ORDER BY title COLLATE NOCASE LIMIT ?",
                (*UNASSIGNED_MEDIA_TYPES, UNASSIGNED_STRIP_CAP),
            ).fetchall()]

    return templates.TemplateResponse(
        request, "series.html",
        {
            "series_list": series,
            "series_names": series_names,
            "q": q,
            "has_hardcover": has_hardcover,
            # The radar needs both flags; every watch control hides otherwise.
            "radar_on": feature_enabled("release_radar") and feature_enabled("hardcover"),
            "unassigned_items": unassigned_items,
            "unassigned_total": unassigned_total,
        },
    )


@router.get("/series/{name:path}")
async def series_detail_page(request: Request, name: str, _=Depends(require_role("viewer")),
                             __=Depends(require_feature("series"))):
    """One series: its items, its actions, and the stored Hardcover list.

    The labels on the stored list are computed here, on the viewer's own
    scoped connection, so a private volume the viewer cannot see never reads
    as owned (design §2). The route makes no outbound call.
    """
    name = name.strip()
    if not name:
        raise HTTPException(status_code=404, detail="Series not found")
    templates = request.app.state.templates
    with get_db() as db:
        entries = series_list(db, name=name)
        if not entries:
            raise HTTPException(status_code=404, detail="Series not found")
        entry = entries[0]
        # The check route's `local` read, matched on TRIM like series_list's
        # name filter, so a legacy padded name opens its page with its items.
        local = db.execute(
            "SELECT id, title, owned, hardcover_book_id, series_position, "
            f"{lists.WISHLISTED_SQL} AS wishlisted FROM items_live i "
            "WHERE TRIM(series_name) = ? COLLATE NOCASE",
            (name,),
        ).fetchall()
        row = db.execute(
            "SELECT hc_books FROM series_meta_live WHERE TRIM(name) = ? COLLATE NOCASE",
            (name,),
        ).fetchone()
        # rename's merge warning reads every series name, not only this one.
        series_names = _all_series_names(db)
        has_hardcover = bool(get_setting(db, "hardcover_token"))
        cfg = buy_links.configured(db) if feature_enabled("buy_links") else None

    books = _parse_stored_books(row["hc_books"]) if row is not None and row["hc_books"] else None
    stored = series_completeness.build_result(entry["name"], books, local, cfg) if books is not None else None

    return templates.TemplateResponse(
        request, "series_detail.html",
        {
            "series": entry,
            "stored": stored,
            "has_hardcover": has_hardcover,
            "radar_on": feature_enabled("release_radar") and feature_enabled("hardcover"),
            "series_names": series_names,
        },
    )


def _parse_stored_books(raw) -> list | None:
    """The stored Hardcover list, or None when it is not the shape a check
    writes (a hand-edited database or an older build): the page then reads as
    never checked, and the next check overwrites the value instead of a 500."""
    try:
        books = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        return None
    if not isinstance(books, list):
        return None
    for b in books:
        if not isinstance(b, dict) or "hardcover_book_id" not in b:
            return None
        try:
            hash(b["hardcover_book_id"])
        except TypeError:
            return None
        if not isinstance(b.get("title"), str) or "series_position" not in b:
            return None
        # build_result reads `b.get("authors") or ""`, and Hardcover sends
        # None for a book with no credited author, so None is a valid value.
        if b.get("authors") is not None and not isinstance(b["authors"], str):
            return None
        # classify reads `float(series_position)`; an oversized int raises
        # OverflowError and a NaN/inf would sort wrongly, so only None or a
        # finite, float-safe number passes.
        if b["series_position"] is not None:
            try:
                if not math.isfinite(float(b["series_position"])):
                    return None
            except (TypeError, ValueError, OverflowError):
                return None
        # The check never stores `buy_links` (build_result adds them at read
        # time), so a stored key is foreign. The card iterates it as a list of
        # {store, ...} dicts; anything else is rejected, not stripped, like
        # every other wrong shape here.
        if "buy_links" in b and not (
                isinstance(b["buy_links"], list)
                and all(isinstance(l, dict) and isinstance(l.get("store"), str)
                        for l in b["buy_links"])):
            return None
    return books


@router.get("/api/series/check")
async def check_series(name: str = "", _=Depends(require_role("viewer")),
                       __=Depends(require_feature("series"))):
    """Compare a local series against Hardcover's full listing."""
    name = name.strip()
    if not name:
        return {"ok": False, "message": i18n.gettext("Series name required")}

    with get_db() as db:
        token = get_setting(db, "hardcover_token")
        if not token:
            return {"ok": False, "message": i18n.gettext("Hardcover integration not configured")}
        on = feature_enabled("buy_links")
        cfg = buy_links.configured(db) if on else None
        local = db.execute(
            "SELECT id, title, owned, hardcover_book_id, series_position, "
            f"{lists.WISHLISTED_SQL} AS wishlisted FROM items_live i "
            "WHERE series_name = ? COLLATE NOCASE",
            (name,),
        ).fetchall()
        # Row 14d: a viewer's `local` omits private items, so its missing
        # count is a viewer's count, not the library's. Read here, on the
        # connection whose scope answered `local`.
        sees_private = db.execute(f"SELECT {household.SEES_PRIVATE_SQL}").fetchone()[0] == 1
        # Hardcover is a book database: a series whose live items are all
        # games (an IGDB franchise) is refused before any request goes out
        # (#263). A name with no live items keeps today's answer, which
        # stores nothing.
        if local and not _is_book_family(db, name):
            return JSONResponse({"ok": False, "message": i18n.gettext(
                "Only a series with a book in it can be checked on Hardcover.")},
                status_code=409)

    books = await hardcover.get_series_books(name, token)
    if books is None:
        return {"ok": False, "message": i18n.gettext("Series not found on Hardcover (or lookup failed)")}

    result = series_completeness.build_result(name, books, local, cfg)

    # Cache the result only for a series the library actually holds. This is a
    # viewer-role GET, so without the guard any name Hardcover recognises would
    # let a viewer create series_meta rows for series that do not exist here —
    # and a check against an empty local set is meaningless anyway (every book
    # would read as "missing"). Same not-found rule the complete endpoint uses.
    # `series_meta` is a library fact, so only a connection that sees every
    # item stores it (row 14d, triage gemini-R1): a viewer's check of a series
    # with a private volume still answers, and does not overwrite the owner's
    # stored `hc_missing` with a count that leaves that volume out.
    # The list stored is `books` as get_series_books returned it, not the
    # labelled rows: status is recomputed against the library at read time.
    # The guard and the write share one locked transaction: Remove all can run
    # during the Hardcover await, and a row written after it would outlive the
    # series (#262, G18). Only "the series is gone" skips the write; a volume
    # added during the await does not, and the next check absorbs it. The
    # re-check matches the way `local` was read (no TRIM), so the guard and
    # the read agree on what "this series" is.
    if local and sees_private:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            still_there = db.execute(
                "SELECT 1 FROM items_live WHERE series_name = ? COLLATE NOCASE LIMIT 1",
                (name,),
            ).fetchone()
            if still_there is None:
                db.rollback()
            else:
                _upsert_series_check(db, name, result["total"], result["missing"],
                                     json.dumps(books))
                db.commit()

    return result


@router.post("/api/series/watch-all")
async def watch_all_complete_series(_=Depends(require_role("editor")),
                                    __=Depends(require_feature("series")),
                                    ___=Depends(require_feature("release_radar")),
                                    ____=Depends(require_feature("hardcover"))):
    """Watch every series whose last Hardcover check found nothing missing.

    Declared above every `{name:path}` route (G119). `hc_missing = 0` is the
    only stored Hardcover fact about completeness; a manual "complete" flag
    does not count. Called by HTMX only: an empty body (the button carries
    `hx-swap="none"`, G54), a toast, and a refresh when anything was added.
    A series with no book item never qualifies, even with an old
    `hc_missing = 0` row from before game franchises were refused (#263).
    """
    candidates = (
        "FROM series_meta_live m WHERE m.hc_missing = 0 "
        "AND EXISTS (SELECT 1 FROM items_live i "
        "WHERE i.series_name = m.name COLLATE NOCASE "
        f"AND i.media_type IN {_BOOK_FAMILY_IN})"
    )
    with get_db() as db:
        # One locked transaction for the count and the insert, so the toast
        # describes the set the insert acted on (G18, diff-review codex-M3).
        db.execute("BEGIN IMMEDIATE")
        eligible = db.execute("SELECT COUNT(*) " + candidates, BOOK_FAMILY_TYPES).fetchone()[0]
        cur = db.execute(
            "INSERT OR IGNORE INTO release_watches (series_name, household_id) "
            "SELECT m.name, m.household_id " + candidates,
            BOOK_FAMILY_TYPES,
        )
        added = cur.rowcount
        db.commit()
    if not added:
        # rowcount 0 means either nothing qualifies or everything that does is
        # already watched; the second must not send the user off to re-check.
        message = (f"All {eligible} complete series are already watched" if eligible
                   else "No checked, complete series to add — run Check completeness first")
        return Response(status_code=200, headers={"HX-Trigger": items_common._toast_header(
            message, "info")})
    return Response(status_code=200, headers={
        "HX-Trigger": items_common._toast_header(
            f"Watching {added} more series"),
        "HX-Refresh": "true",
    })


def _upsert_series_check(db, name: str, hc_total: int, hc_missing: int,
                         hc_books_json: str) -> None:
    """Persist a Hardcover series-check result (check_series's cache fill).

    Deliberately separate from _upsert_series_description: this write only
    happens on a successful Hardcover lookup and must never disturb the
    human-authored synopsis (description/source) or the manual completeness
    override (complete) — it sets ONLY hc_total, hc_missing, hc_checked_at
    and hc_books.

    `hc_books_json` is Hardcover's list as get_series_books returned it, JSON
    encoded, with no per-row status. check_series calls this only after its
    `books is None` return, so a failed lookup never overwrites a stored list
    (G137) — keep the store below that return.
    """
    _upsert_series_check_row(db, name, hc_total, hc_missing, None, hc_books_json)


def _upsert_series_check_row(db, name: str, hc_total, hc_missing, checked_at,
                             hc_books_json=None) -> None:
    """_upsert_series_check with an explicit check timestamp.

    `checked_at=None` stamps the write as happening now (a fresh check). A
    rename carrying an existing result across passes the original timestamp
    and the stored list, so the card keeps saying when the series was really
    checked and what Hardcover listed then.
    """
    db.execute(
        "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at, hc_books, household_id) "
        "VALUES (?, ?, ?, COALESCE(?, datetime('now')), ?, ?) "
        "ON CONFLICT(household_id, name) DO UPDATE SET "
        "hc_total = excluded.hc_total, "
        "hc_missing = excluded.hc_missing, "
        "hc_checked_at = excluded.hc_checked_at, "
        "hc_books = excluded.hc_books "
        "WHERE series_meta.household_id = excluded.household_id",
        (name, hc_total, hc_missing, checked_at, hc_books_json, household.scope_id(db)),
    )


def _gc_empty_series_meta(db, name: str) -> None:
    """Drop a series_meta row that no longer carries anything.

    Distinct from database.gc_orphaned_series_meta, which drops rows no item
    references any more. This one drops rows whose every meaningful column is
    empty — the state a cleared synopsis leaves behind on a series that was
    never marked complete and never checked against Hardcover (no counts, no
    check date and no stored Hardcover list).
    """
    db.execute(
        "DELETE FROM series_meta WHERE name = ? COLLATE NOCASE "
        "AND household_id = (SELECT household_id FROM temp._scope) "
        "AND description IS NULL AND complete IS NULL "
        "AND hc_total IS NULL AND hc_missing IS NULL AND hc_checked_at IS NULL "
        "AND hc_books IS NULL",
        (name,),
    )


def _upsert_series_description(db, name: str, description: str, source: str) -> None:
    """Shared upsert used by both the manual-edit and Hardcover-fetch endpoints."""
    db.execute(
        "INSERT INTO series_meta (name, description, source, updated_at, household_id) "
        "VALUES (?, ?, ?, datetime('now'), ?) "
        "ON CONFLICT(household_id, name) DO UPDATE SET "
        "description = excluded.description, "
        "source = excluded.source, "
        "updated_at = excluded.updated_at "
        "WHERE series_meta.household_id = excluded.household_id",
        (name, description, source, household.scope_id(db)),
    )


@router.post("/api/series/{name:path}/description")
async def set_series_description(name: str, description: str = Form(""),
                                  _=Depends(require_role("editor")),
                                  __=Depends(require_feature("series"))):
    """Upsert the free-text synopsis for a series in series_meta.

    `{name:path}` (not a plain `{name}`) so series names containing a slash
    (e.g. "Foo / Bar") round-trip through the URL — a bare path param stops
    matching at the first `/`.

    An empty/whitespace description clears the synopsis rather than storing an
    empty string, and drops the row entirely once nothing else is left on it.
    This keeps the table free of empty rows and matches the orphan-GC direction
    planned for series_name changes on items (mirrors the tag GC in tags.py's
    remove_tag). The row can no longer be deleted outright: since #15 it also
    carries the completeness override and the cached Hardcover check, and
    clearing a synopsis must not silently discard those.
    """
    name = name.strip()
    if not name:
        return {"ok": False, "message": i18n.gettext("Series name required")}

    description = (description or "").strip()

    with get_db() as db:
        if description:
            _upsert_series_description(db, name, description, "manual")
        else:
            db.execute(
                "UPDATE series_meta SET description = NULL, source = NULL, "
                "updated_at = datetime('now') WHERE name = ? COLLATE NOCASE "
                "AND household_id = (SELECT household_id FROM temp._scope)",
                (name,),
            )
            _gc_empty_series_meta(db, name)
        return {"ok": True, "name": name, "description": description or None}


def _upsert_series_complete(db, name: str, complete: int | None) -> None:
    """Set or clear the manual completeness override.

    Independent of _upsert_series_description and _upsert_series_check —
    sets ONLY the complete column, never description/source/hc_*.
    """
    db.execute(
        "INSERT INTO series_meta (name, complete, household_id) "
        "VALUES (?, ?, ?) "
        "ON CONFLICT(household_id, name) DO UPDATE SET complete = excluded.complete "
        "WHERE series_meta.household_id = excluded.household_id",
        (name, complete, household.scope_id(db)),
    )


@router.post("/api/series/{name:path}/complete")
async def set_series_complete(name: str, complete: str = Form(...),
                              _=Depends(require_role("editor")),
                              __=Depends(require_feature("series"))):
    """Set or clear the manual "series complete" override in series_meta.

    This is the top-priority signal in the three-state completeness model
    (manual override > stored Hardcover check > local gap detection):
    Hardcover's series data is often wrong or sparse (novellas, omnibuses),
    so the user must be able to declare done-ness regardless of what a check
    says.

    `{name:path}` (not a plain `{name}`) so series names containing a slash
    (e.g. "Foo / Bar") round-trip through the URL — a bare path param stops
    matching at the first `/`, same reason as the description, rename, and
    remove-all endpoints.

    Form contract: `complete=1` marks the series manually complete;
    `complete=0` clears the override back to auto (NULL, i.e. fall through
    to the stored Hardcover check or local gap detection). No other values
    are accepted.
    """
    name = name.strip()
    if not name:
        return {"ok": False, "message": i18n.gettext("Series name required")}

    complete = (complete or "").strip()
    if complete not in ("0", "1"):
        return {"ok": False, "message": i18n.gettext("complete must be '0' or '1'")}
    value = 1 if complete == "1" else None

    with get_db() as db:
        count = db.execute(
            "SELECT COUNT(*) AS c FROM items_live WHERE series_name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()["c"]
        if not count:
            return {"ok": False, "message": i18n.gettext("Series not found")}

        _upsert_series_complete(db, name, value)

        return {"ok": True, "name": name, "complete": bool(value)}


@router.post("/api/series/{name:path}/watch")
async def set_series_watch(request: Request, name: str, watch: str = Form(...),
                           _=Depends(require_role("editor")),
                           __=Depends(require_feature("series")),
                           ___=Depends(require_feature("release_radar")),
                           ____=Depends(require_feature("hardcover"))):
    """Watch (`watch=1`) or stop watching (`watch=0`) a series for new volumes.

    JSON for the Series card's `fetch`. An HTMX request (the `/upcoming`
    Stop watching button) gets an empty body (`hx-swap="none"` on the button,
    G54), a toast, and a refresh. Stopping a watch deletes its announced rows
    with it (ON DELETE CASCADE).
    """
    is_htmx = request.headers.get("HX-Request") == "true"
    name = name.strip()
    watch = (watch or "").strip()

    def refuse(message):
        if is_htmx:
            return Response(status_code=200, headers={
                "HX-Trigger": items_common._toast_header(message, "error")})
        return {"ok": False, "message": message}

    if not name:
        return refuse("Series name required")
    if watch not in ("0", "1"):
        return refuse("watch must be '0' or '1'")

    with get_db() as db:
        if watch == "1":
            # Guard-then-write: take the write lock first (G18).
            db.execute("BEGIN IMMEDIATE")
            count = db.execute(
                "SELECT COUNT(*) AS c FROM items_live WHERE series_name = ? COLLATE NOCASE",
                (name,),
            ).fetchone()["c"]
            if not count:
                db.rollback()
                return refuse("Series not found")
            # Book-family only (#263), decided under the same lock. An HTMX
            # caller gets a toast, since htmx never swaps a 4xx (G145).
            if not _is_book_family(db, name):
                db.rollback()
                message = i18n.gettext("Only a series with a book in it can be watched.")
                if is_htmx:
                    return refuse(message)
                return JSONResponse({"ok": False, "message": message}, status_code=409)
            db.execute(
                "INSERT OR IGNORE INTO release_watches (series_name, household_id) VALUES (?, ?)",
                (name, household.scope_id(db)),
            )
            db.commit()
        else:
            # No live-series guard: an item edit can empty a watched series,
            # and /upcoming still shows its rows, so Stop watching must work.
            db.execute(
                "DELETE FROM release_watches WHERE series_name = ? COLLATE NOCASE "
                "AND household_id = (SELECT household_id FROM temp._scope)",
                (name,),
            )

    watched = watch == "1"
    if is_htmx:
        message = (i18n.gettext("Watching %(name)s") if watched else i18n.gettext("Stopped watching %(name)s")) % {"name": name}
        return Response(status_code=200, headers={
            "HX-Trigger": items_common._toast_header(message),
            "HX-Refresh": "true",
        })
    return {"ok": True, "watched": watched}


@router.post("/api/series/{name:path}/rename")
async def rename_series(name: str, new_name: str = Form(""),
                        _=Depends(require_role("editor")),
                        __=Depends(require_feature("series"))):
    """Move every item in a series to another series name.

    Renaming onto a name that already has books *merges* the two — the direct
    fix for the duplicate series records Hardcover produces (three "Dune").
    `series_position` is deliberately left alone: two books legitimately
    ending up at #1 is better than silently renumbering the user's data, and
    the existing gap detection surfaces the result on the merged card.

    `{name:path}` for the same slash-in-name reason as the description
    endpoints. Editor role matches update_item — an editor can already do
    this one item at a time.
    """
    name = name.strip()
    new_name = (new_name or "").strip()
    if not name:
        return {"ok": False, "message": i18n.gettext("Series name required")}
    if not new_name:
        return {"ok": False, "message": i18n.gettext("New series name required")}
    if len(new_name) > MAX_SERIES_NAME:
        return {"ok": False,
                "message": i18n.gettext("Series name too long (max %(max)s chars)") % {"max": MAX_SERIES_NAME}}
    # NOCASE is how every other series lookup matches, so a case-only edit is
    # a no-op at the database level rather than a rename.
    if name.casefold() == new_name.casefold():
        return {"ok": False, "message": i18n.gettext("That is already the series name")}

    with get_db() as db:
        # One write lock over the guards and the writes (G18).
        db.execute("BEGIN IMMEDIATE")
        count = db.execute(
            "SELECT COUNT(*) AS c FROM items_live WHERE series_name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()["c"]
        if not count:
            return {"ok": False, "message": i18n.gettext("Series not found")}
        # Both reads happen before the UPDATE, while the two names still
        # describe distinct sets of items.
        merged = bool(db.execute(
            "SELECT 1 FROM items_live WHERE series_name = ? COLLATE NOCASE LIMIT 1",
            (new_name,),
        ).fetchone())
        src_meta = db.execute(
            "SELECT description, source, complete, hc_total, hc_missing, hc_checked_at, "
            "hc_books FROM series_meta_live WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()
        dst_meta = db.execute(
            "SELECT description, complete, hc_total, hc_missing, hc_checked_at "
            "FROM series_meta_live WHERE name = ? COLLATE NOCASE",
            (new_name,),
        ).fetchone()

        db.execute(
            "UPDATE items SET series_name = ? WHERE series_name = ? COLLATE NOCASE AND household_id = (SELECT household_id FROM temp._scope)",
            (new_name, name),
        )

        # The whole meta row follows the series, or the rename quietly loses
        # it. Each group is carried independently, on the same rule: on a
        # merge the destination's own value wins, otherwise the source's moves
        # across (a plain rename is just that case with no destination row).
        # The groups are separate because the upserts are — writing the
        # synopsis must not clobber a stored check, and vice versa.
        # gc_orphaned_series_meta then drops the source row now that nothing
        # references it — same connection, after the UPDATE, as its docstring
        # requires.
        src_desc = (src_meta["description"] or "").strip() if src_meta else ""
        dst_desc = (dst_meta["description"] or "").strip() if dst_meta else ""
        if src_desc and not dst_desc:
            _upsert_series_description(db, new_name, src_meta["description"],
                                       src_meta["source"])

        # Completeness override: the destination's own flag wins when it has one.
        if src_meta and src_meta["complete"] is not None and (
                not dst_meta or dst_meta["complete"] is None):
            _upsert_series_complete(db, new_name, src_meta["complete"])

        # Cached Hardcover check: carried as one unit — a total without its
        # matching missing count, check date and stored Hardcover list is not
        # a usable result. On a merge the counts and the list describe the
        # destination's own listing, so they only move across when the
        # destination has never been checked.
        if src_meta and src_meta["hc_checked_at"] is not None and (
                not dst_meta or dst_meta["hc_checked_at"] is None):
            _upsert_series_check_row(db, new_name, src_meta["hc_total"],
                                     src_meta["hc_missing"], src_meta["hc_checked_at"],
                                     src_meta["hc_books"])

        # The watch follows the series. Onto an already-watched name the
        # UPDATE is a no-op and the DELETE drops the source watch (its rows
        # cascade), so the target's snapshot survives.
        db.execute(
            "UPDATE OR IGNORE release_watches SET series_name = ? "
            "WHERE series_name = ? COLLATE NOCASE "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (new_name, name),
        )
        db.execute(
            "DELETE FROM release_watches WHERE series_name = ? COLLATE NOCASE "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (name,),
        )

        gc_orphaned_series_meta(db, name)

        return {"ok": True, "name": new_name, "merged": merged, "count": count}


@router.post("/api/series/{name:path}/remove-all")
async def remove_all_from_series(name: str, _=Depends(require_role("editor")),
                                 __=Depends(require_feature("series"))):
    """Disband a series: clear series_name on every item that belongs to it.

    The items themselves are untouched — only the series link is dropped.
    `{name:path}` for the same slash-in-name reason as the description and
    rename endpoints; editor role matches them too.
    """
    name = name.strip()
    if not name:
        return {"ok": False, "message": i18n.gettext("Series name required")}

    with get_db() as db:
        cur = db.execute(
            "UPDATE items SET series_name = NULL WHERE series_name = ? COLLATE NOCASE AND household_id = (SELECT household_id FROM temp._scope)",
            (name,),
        )
        count = cur.rowcount
        if not count:
            return {"ok": False, "message": i18n.gettext("Series not found")}

        # Same connection, after the UPDATE — nothing references this name
        # any more, so its series_meta row (if any) is garbage, and so is its
        # watch (its announced rows cascade).
        gc_orphaned_series_meta(db, name)
        db.execute(
            "DELETE FROM release_watches WHERE series_name = ? COLLATE NOCASE "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (name,),
        )

        return {"ok": True, "count": count}


@router.post("/api/series/{name:path}/fetch-description")
async def fetch_series_description(name: str, _=Depends(require_role("editor")),
                                   __=Depends(require_feature("series"))):
    """Fetch a series' synopsis from Hardcover and persist it (source='hardcover').

    Mirrors check_series's token lookup. Never writes a row on failure — a
    missing token, an unfound series, or an empty/failed lookup all just
    return {"ok": False, ...}.
    """
    name = name.strip()
    if not name:
        return {"ok": False, "message": i18n.gettext("Series name required")}

    with get_db() as db:
        token = get_setting(db, "hardcover_token")
        if not token:
            return {"ok": False, "message": i18n.gettext("Hardcover integration not configured")}

    description = await hardcover.get_series_description(name, token)
    if not description:
        # Not a failure: most Hardcover series carry no description at all.
        # Flagged as `empty` so the UI can say so plainly instead of showing
        # an error, which reads as "the button is broken".
        return {"ok": False, "empty": True,
                "message": i18n.gettext("Hardcover has no synopsis for this series — add one below")}

    with get_db() as db:
        _upsert_series_description(db, name, description, "hardcover")

    return {"ok": True, "description": description}
