"""Series completion tracking. See .devdocs/archive/completed/SERIES_TRACKING.md.

/series groups the library by series_name with local gap inference;
/api/series/check consults Hardcover for the full series so missing volumes
can be added to the wishlist via the existing add-to-shelf endpoint.
"""
import json
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app import household, i18n
from app.auth import require_role
from app.features import feature_enabled, require_feature
from app.config import BOOK_MEDIA_TYPES
from app.database import gc_orphaned_series_meta, get_db, get_setting
from app.routers import items_common
from app.services import lists
from app.services import buy_links, hardcover, provider_fields, series_completeness, series_defaults, series_names, up_next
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

# One name equivalence for every series comparison (#272): TRIM plus ASCII
# NOCASE, defined in app/services/series_names.py. MATCH_SQL does not trim its
# bound parameter, so every route strips its `name` before it binds it.
_MATCH_SERIES = series_names.MATCH_SQL.format(col="series_name")
_MATCH_META = series_names.MATCH_SQL.format(col="name")
# Whether series `name` has any live item. The pre-lock reads use it.
_EXISTS_SQL = f"SELECT EXISTS(SELECT 1 FROM items_live WHERE {_MATCH_SERIES})"
# Whether series `name` has any live book-family item (`_is_book_family`).
# The locked re-checks of the check and synopsis routes read it. Their lock
# probes, and the watch route's, key on this text (G106).
_BOOK_FAMILY_SQL = (
    f"SELECT EXISTS(SELECT 1 FROM items_live WHERE {_MATCH_SERIES} "
    f"AND media_type IN {_BOOK_FAMILY_IN})"
)


def _held_books(db, books) -> dict:
    """{Hardcover id: item id} of the listed books that **+ Wishlist** would
    refuse as already in the library (`hardcover.add_to_shelf`), whatever their
    series is called."""
    ids = [i for b in books if (i := provider_fields.whole(b["hardcover_book_id"])) is not None]
    return {r["hardcover_book_id"]: r["id"] for r in db.execute(
        "SELECT i.id, i.hardcover_book_id FROM items_live i "
        "WHERE i.hardcover_book_id IN (SELECT value FROM json_each(?)) "
        f"AND (i.owned = 1 OR {lists.WISHLISTED_SQL}) ORDER BY i.id DESC", (json.dumps(ids),))}


def _series_exists(db, name: str) -> bool:
    """Whether any live item belongs to series `name` (`name` already stripped)."""
    return bool(db.execute(_EXISTS_SQL, (name,)).fetchone()[0])


def _is_book_family(db, name: str) -> bool:
    """Whether any live item in series `name` is a book type (#263).

    Matches the series with `_MATCH_SERIES` (TRIM plus NOCASE), the same
    fragment the check and watch routes read with, so the guard and the read
    agree on what "this series" is.
    """
    return bool(db.execute(_BOOK_FAMILY_SQL, (name, *BOOK_FAMILY_TYPES)).fetchone()[0])


def _all_series_names(db) -> list[str]:
    """Every live series name, one per series (TRIM plus NOCASE group), in
    its trimmed spelling. rename's merge warning reads this, so it is never
    narrowed by a search."""
    return [r[0] for r in db.execute(
        "SELECT MIN(TRIM(series_name)) FROM items_live "
        "WHERE series_name IS NOT NULL AND TRIM(series_name) != '' "
        "GROUP BY TRIM(series_name) COLLATE NOCASE "
        "ORDER BY TRIM(series_name) COLLATE NOCASE"
    ).fetchall()]


def _tag_ids_by_series(db, names) -> dict[str, str]:
    """{name: its tag ids as "3 5"} for the series in `names` that have tags.
    rename's merge warning reads it to say when a merge drops tags."""
    ids: dict[str, list[str]] = {}
    for row in db.execute("SELECT series_name, tag_id FROM series_tags_live ORDER BY tag_id"):
        ids.setdefault(series_names.key(row["series_name"]), []).append(str(row["tag_id"]))
    return {n: " ".join(ids[series_names.key(n)]) for n in names if series_names.key(n) in ids}


@router.get("/series")
async def series_page(request: Request, q: str = "", _=Depends(require_role("viewer")),
                      __=Depends(require_feature("series"))):
    templates = request.app.state.templates
    q = q.strip()[:MAX_SERIES_NAME]
    unassigned_total = 0
    unassigned_items: list[dict] = []
    with get_db() as db:
        series = series_list(db, q=q or None)
        all_series_names = _all_series_names(db) if q else [s["name"] for s in series]
        series_tag_ids = _tag_ids_by_series(db, all_series_names)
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
            "series_names": all_series_names,
            "series_tag_ids": series_tag_ids,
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
        raise HTTPException(status_code=404, detail=i18n.gettext("Series not found"))
    templates = request.app.state.templates
    with get_db() as db:
        db.execute("BEGIN")  # one snapshot for the status and the queue (G228)
        entries = series_list(db, name=name)
        if not entries:
            raise HTTPException(status_code=404, detail=i18n.gettext("Series not found"))
        entry = entries[0]
        following = entry["next_volume"]
        up_next_control = up_next.control(db, following["item"]) if following else None
        # The check route's `local` read, on the same name fragment, so a
        # legacy padded name opens its page with its items.
        # Book rows only, as in the check route (#271).
        local = db.execute(
            "SELECT id, title, owned, hardcover_book_id, series_position, series_label, "
            f"{lists.WISHLISTED_SQL} AS wishlisted FROM items_live i "
            f"WHERE {_MATCH_SERIES} AND i.media_type IN {_BOOK_FAMILY_IN}",
            (name, *BOOK_FAMILY_TYPES),
        ).fetchall()
        row = db.execute(
            f"SELECT hc_books FROM series_meta_live WHERE {_MATCH_META}",
            (name,),
        ).fetchone()
        # rename's merge warning reads every series name, not only this one.
        all_series_names = _all_series_names(db)
        series_tag_ids = _tag_ids_by_series(db, all_series_names)
        series_tags = series_defaults.for_page(db, name)
        has_hardcover = bool(get_setting(db, "hardcover_token"))
        cfg = buy_links.configured(db) if feature_enabled("buy_links") else None
        books = series_completeness.parse_stored_books(row["hc_books"]) if row is not None and row["hc_books"] else None
        held = _held_books(db, books) if books else None

    stored = series_completeness.build_result(entry["name"], books, local, cfg, held) if books is not None else None

    return templates.TemplateResponse(
        request, "series_detail.html",
        {
            "series": entry,
            "stored": stored,
            "up_next": up_next_control,
            "has_hardcover": has_hardcover,
            "radar_on": feature_enabled("release_radar") and feature_enabled("hardcover"),
            "series_names": all_series_names,
            "series_tag_ids": series_tag_ids,
            "series_name": name,
            "series_tags": series_tags,
        },
    )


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
        # `local` holds book rows only: Hardcover lists books, so no game row
        # can be a correct match at any pass of classify, not even a tie-in
        # whose title equals a novel's (#271).
        local = db.execute(
            "SELECT id, title, owned, hardcover_book_id, series_position, series_label, "
            f"{lists.WISHLISTED_SQL} AS wishlisted FROM items_live i "
            f"WHERE {_MATCH_SERIES} AND i.media_type IN {_BOOK_FAMILY_IN}",
            (name, *BOOK_FAMILY_TYPES),
        ).fetchall()
        # Row 14d: a viewer's `local` omits private items, so its missing
        # count is a viewer's count, not the library's. Read here, on the
        # connection whose scope answered `local`.
        sees_private = db.execute(f"SELECT {household.SEES_PRIVATE_SQL}").fetchone()[0] == 1
        # Hardcover is a book database: a series whose live items are all
        # games (an IGDB franchise) is refused before any request goes out
        # (#263). `local` is book rows only, so "live items, none of them
        # books" is an empty `local` for a name that exists. A name with no
        # live items keeps today's answer, which stores nothing.
        if not local and _series_exists(db, name):
            return JSONResponse({"ok": False, "message": i18n.gettext(
                "Only a series with a book in it can be checked on Hardcover.")},
                status_code=409)

    books = await hardcover.get_series_books(name, token)
    if books is None:
        return {"ok": False, "message": i18n.gettext("Series not found on Hardcover (or lookup failed)")}

    with get_db() as db:
        held = _held_books(db, books)
    result = series_completeness.build_result(name, books, local, cfg, held)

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
    # series (#262, G18). The re-check asks for a book in the series, not just
    # an item: a series whose last book was trashed or moved out during the
    # await, with a game left behind, is not one Hardcover can describe, and
    # nothing is written (#263). A volume added during the await does not skip
    # the write; the next check absorbs it. The re-check and the `local` read
    # share `_MATCH_SERIES` (TRIM plus NOCASE), so the guard and the read
    # agree on what "this series" is.
    if local and sees_private:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not _is_book_family(db, name):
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
    A stored list of the wrong shape never qualifies either: it reads as never
    checked, as on the card (#273). A NULL list (a check from before 0.113.0)
    still does.
    """
    candidates = (
        "FROM series_meta_live m WHERE m.hc_missing = 0 "
        "AND EXISTS (SELECT 1 FROM items_live i "
        f"WHERE {series_names.JOIN_SQL.format(a='i.series_name', b='m.name')} "
        f"AND i.media_type IN {_BOOK_FAMILY_IN})"
    )
    with get_db() as db:
        # One locked transaction for the count and the insert, so the toast
        # describes the set the insert acted on (G18, diff-review codex-M3).
        db.execute("BEGIN IMMEDIATE")
        # The shape check is Python's, not SQL's: one definition of a
        # malformed list (#273). The rows counted are the rows inserted.
        rows = [
            r for r in db.execute(
                "SELECT m.name, m.household_id, m.hc_books " + candidates,
                BOOK_FAMILY_TYPES,
            ).fetchall()
            if r["hc_books"] is None
            or series_completeness.parse_stored_books(r["hc_books"]) is not None
        ]
        # One series per identity key: a legacy padded meta name (" Dune Saga ")
        # and a clean one are the same series (#272, diff-review gemini-F4).
        kept = {}
        for r in rows:
            kept.setdefault((r["household_id"], series_names.key(r["name"])), r)
        eligible = len(kept)
        added = 0
        for r in kept.values():
            # Stored trimmed: the watch's UNIQUE key is NOCASE without TRIM, so a
            # padded insert would sit beside an existing clean watch.
            added += db.execute(
                "INSERT OR IGNORE INTO release_watches (series_name, household_id) "
                "VALUES (?, ?)",
                (r["name"].strip(" "), r["household_id"]),
            ).rowcount
        db.commit()
    if not added:
        # rowcount 0 means either nothing qualifies or everything that does is
        # already watched; the second must not send the user off to re-check.
        message = i18n.gettext("No checked, complete series to add — run Check completeness first")
        if eligible:
            message = i18n.ngettext(
                "%(count)s complete series is already watched",
                "All %(count)s complete series are already watched", eligible) % {"count": eligible}
        return Response(status_code=200, headers={"HX-Trigger": items_common._toast_header(
            message, "info")})
    return Response(status_code=200, headers={
        "HX-Trigger": items_common._toast_header(
            i18n.ngettext("Watching %(count)s more series", "Watching %(count)s more series", added)
            % {"count": added}),
        "HX-Refresh": "true",
    })


# The column groups of a series_meta row (R6). A group is taken whole, so a
# clean row never pairs its own description with another row's source. The
# first column of each group is the one that says whether the group is set.
_META_GROUPS = (
    ("description", "source", "updated_at"),
    ("hc_checked_at", "hc_total", "hc_missing", "hc_books"),
    ("complete",),
    ("default_location_id",),
)


def _meta_unset(value) -> bool:
    """Whether a group's deciding column holds nothing: NULL or a blank string.
    An archive import stores a `''` description verbatim, and the manual form
    and rename both read blank as unset, so the fold does too (diff review D1)."""
    return value is None or (isinstance(value, str) and not value.strip())


def _fold_padded_meta(db, name: str) -> None:
    """Fold this household's padded series_meta rows for `name` into its clean row (#280).

    A legacy row named `' Dune Saga '` is the same series as `'Dune Saga'` to
    every read (TRIM plus NOCASE), but the table's key does not trim, so an
    upsert of the clean name would write a second row beside it. Each upsert
    calls this first, on its own connection and transaction (G18).

    With no clean row, the first padded row (by BINARY name order; the view
    exposes no rowid) is renamed to `name` and becomes the clean row. Each
    other padded row fills a group of `_META_GROUPS` the clean row lacks, and
    is then deleted. The clean row's set groups win. `name` is already
    stripped at every caller.
    """
    padded = db.execute(
        f"SELECT * FROM series_meta_live WHERE {_MATCH_META} AND name <> ? "
        "ORDER BY name COLLATE BINARY",
        (name, name),
    ).fetchall()
    if not padded:
        return
    clean = db.execute(
        "SELECT * FROM series_meta_live WHERE name = ?", (name,)
    ).fetchone()
    if clean is None:
        first, padded = padded[0], padded[1:]
        db.execute(
            "UPDATE series_meta SET name = ? WHERE name = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (name, first["name"]),
        )
        clean = first
    clean = dict(clean)
    for row in padded:
        fill = {}
        for group in _META_GROUPS:
            if _meta_unset(clean[group[0]]) and not _meta_unset(row[group[0]]):
                fill.update({col: row[col] for col in group})
        if fill:
            db.execute(
                "UPDATE series_meta SET "
                + ", ".join(f"{col} = ?" for col in fill)
                + " WHERE name = ? "
                "AND household_id = (SELECT household_id FROM temp._scope)",
                (*fill.values(), name),
            )
            clean.update(fill)
        db.execute(
            "DELETE FROM series_meta WHERE name = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (row["name"],),
        )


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
    _fold_padded_meta(db, name)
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
    never marked complete, never checked against Hardcover (no counts, no
    check date and no stored Hardcover list) and has no default location.
    """
    db.execute(
        f"DELETE FROM series_meta WHERE {_MATCH_META} "
        "AND household_id = (SELECT household_id FROM temp._scope) "
        "AND description IS NULL AND complete IS NULL "
        "AND hc_total IS NULL AND hc_missing IS NULL AND hc_checked_at IS NULL "
        "AND hc_books IS NULL AND default_location_id IS NULL",
        (name,),
    )


def store_default_location(db, name: str, location_id: int | None) -> None:
    """Set or clear the default location of a series (#342). No book moves: only
    a book that joins later gets it (`series_defaults.give_location`). The caller
    holds the write lock and has checked that the location is this library's."""
    _fold_padded_meta(db, name)
    db.execute(
        "INSERT INTO series_meta (name, default_location_id, household_id) VALUES (?, ?, ?) "
        "ON CONFLICT(household_id, name) DO UPDATE SET "
        "default_location_id = excluded.default_location_id "
        "WHERE series_meta.household_id = excluded.household_id",
        (name, location_id, household.scope_id(db)),
    )
    _gc_empty_series_meta(db, name)


def _upsert_series_description(db, name: str, description: str, source: str) -> None:
    """Shared upsert used by both the manual-edit and Hardcover-fetch endpoints."""
    _fold_padded_meta(db, name)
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
        # The upsert's fold reads, then writes: one write lock (G18).
        db.execute("BEGIN IMMEDIATE")
        if description:
            _upsert_series_description(db, name, description, "manual")
        else:
            db.execute(
                "UPDATE series_meta SET description = NULL, source = NULL, "
                f"updated_at = datetime('now') WHERE {_MATCH_META} "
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
    _fold_padded_meta(db, name)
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
        # The guard, the upsert's fold read and the writes share one write
        # lock (G18).
        db.execute("BEGIN IMMEDIATE")
        count = db.execute(
            f"SELECT COUNT(*) AS c FROM items_live WHERE {_MATCH_SERIES}",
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
        return refuse(i18n.gettext("Series name required"))
    if watch not in ("0", "1"):
        return refuse("watch must be '0' or '1'")  # i18n: ok — the switch sends 0 or 1

    with get_db() as db:
        if watch == "1":
            # Guard-then-write: take the write lock first (G18).
            db.execute("BEGIN IMMEDIATE")
            count = db.execute(
                f"SELECT COUNT(*) AS c FROM items_live WHERE {_MATCH_SERIES}",
                (name,),
            ).fetchone()["c"]
            if not count:
                db.rollback()
                return refuse(i18n.gettext("Series not found"))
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
                f"DELETE FROM release_watches WHERE {_MATCH_SERIES} "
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
    # Two names with one series_names.key() are one series to every lookup,
    # so an ASCII-case-only edit is a no-op rather than a rename. `Élan` to
    # `élan` is a real rename (a merge): NOCASE folds ASCII only.
    if series_names.key(name) == series_names.key(new_name):
        return {"ok": False, "message": i18n.gettext("That is already the series name")}

    with get_db() as db:
        # One write lock over the guards and the writes (G18).
        db.execute("BEGIN IMMEDIATE")
        count = db.execute(
            f"SELECT COUNT(*) AS c FROM items_live WHERE {_MATCH_SERIES}",
            (name,),
        ).fetchone()["c"]
        if not count:
            return {"ok": False, "message": i18n.gettext("Series not found")}
        # Both reads happen before the UPDATE, while the two names still
        # describe distinct sets of items.
        merged = bool(db.execute(
            f"SELECT 1 FROM items_live WHERE {_MATCH_SERIES} LIMIT 1",
            (new_name,),
        ).fetchone())
        src_meta = db.execute(
            "SELECT description, source, complete, hc_total, hc_missing, hc_checked_at, "
            f"hc_books, default_location_id FROM series_meta_live WHERE {_MATCH_META}",
            (name,),
        ).fetchone()
        # Fold the destination's padded rows first, so the TRIM read below
        # meets one row and a value on a padded row counts as the
        # destination's own (codex-R3).
        _fold_padded_meta(db, new_name)
        dst_meta = db.execute(
            "SELECT description, complete, hc_total, hc_missing, hc_checked_at "
            f"FROM series_meta_live WHERE {_MATCH_META}",
            (new_name,),
        ).fetchone()

        # The tags and the default location too, and here the books that move onto
        # a series that has them join it (#342). The answer is read before the
        # UPDATE, like the rest. What only the source has moves after the join.
        joining = series_defaults.renaming(db, name, new_name)
        db.execute(
            f"UPDATE items SET series_name = ? WHERE {_MATCH_SERIES} AND household_id = (SELECT household_id FROM temp._scope)",
            (new_name, name),
        )
        series_defaults.joined(db, new_name, joining, series_defaults.BY_HAND)
        series_defaults.take_over_tags(db, name, new_name)
        if src_meta and src_meta["default_location_id"] is not None and (
                series_defaults.default_location(db, new_name) is None):
            store_default_location(db, new_name, src_meta["default_location_id"])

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
            f"WHERE {_MATCH_SERIES} "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (new_name, name),
        )
        db.execute(
            f"DELETE FROM release_watches WHERE {_MATCH_SERIES} "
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
            f"UPDATE items SET series_name = NULL WHERE {_MATCH_SERIES} AND household_id = (SELECT household_id FROM temp._scope)",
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
            f"DELETE FROM release_watches WHERE {_MATCH_SERIES} "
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
    return {"ok": False, ...}. A series with live items, none of them books,
    is refused with a 409 before any request goes out (#270), and a series
    removed during the lookup is never written.
    """
    name = name.strip()
    if not name:
        return {"ok": False, "message": i18n.gettext("Series name required")}

    with get_db() as db:
        token = get_setting(db, "hardcover_token")
        if not token:
            return {"ok": False, "message": i18n.gettext("Hardcover integration not configured")}
        # Hardcover is a book database: a series whose live items are all
        # games is refused before any request goes out, as the check route
        # does (#263, #270). A name with no live items keeps today's answer.
        had_items = _series_exists(db, name)
        if had_items and not _is_book_family(db, name):
            return JSONResponse({"ok": False, "message": i18n.gettext(
                "Only a series with a book in it can be fetched from Hardcover.")},
                status_code=409)

    description = await hardcover.get_series_description(name, token)
    if not description:
        # Not a failure: most Hardcover series carry no description at all.
        # Flagged as `empty` so the UI can say so plainly instead of showing
        # an error, which reads as "the button is broken".
        return {"ok": False, "empty": True,
                "message": i18n.gettext("Hardcover has no synopsis for this series — add one below")}

    # Same shape and reason as the check route's guard: Remove all can run
    # during the Hardcover await, and a row written after it would outlive the
    # series (#262, #270, G18). So the re-check and the write share one locked
    # transaction. The re-check asks for a book in the series, so a series
    # whose last book left during the await, with a game behind, stores
    # nothing. `had_items` false keeps today's behaviour for a name with no
    # items: the synopsis is stored without a re-check.
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if had_items and not _is_book_family(db, name):
            db.rollback()
            return {"ok": False, "message": i18n.gettext("This series no longer exists.")}
        _upsert_series_description(db, name, description, "hardcover")
        db.commit()

    return {"ok": True, "description": description}
