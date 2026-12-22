"""The series list — one query for the /series page and the v1 API."""
from app.config import BOOK_MEDIA_TYPES
from app.services import lists, series_completeness, series_names, series_number


def find_gaps(positions: list) -> list[int]:
    """Missing integer positions between 1 and the highest whole-numbered
    position. Fractional positions (novellas: 2.5) are ignored for gap math."""
    ints = set()
    for p in positions:
        if p is None:
            continue
        try:
            f = float(p)
        except (TypeError, ValueError):
            continue
        if f.is_integer() and f >= 1:
            ints.add(int(f))
    if not ints:
        return []
    return [n for n in range(1, max(ints) + 1) if n not in ints]


def next_volume(items: list[dict]) -> dict | None:
    """The reader's next volume in one series, or None.

    `items` is one series in shelf order, as `series_list` builds it, with the
    scope user's own `reading_status`. A series counts as started once a volume
    is finished, in progress or paused; before that there is nothing to
    continue. A volume in progress is the answer itself. Otherwise it is the
    first unread volume after the last finished one: an earlier volume the
    reader skipped is not "next", and one they gave up on is passed over.

    A position counts once: a book already heard as an audiobook is not next.
    A volume with no position has no place in the order, so it never counts.

    `missing` is the first whole number between the last finished volume and
    this one that the library has no item for, so a hole is named, not skipped.
    """
    placed = [i for i in items if i["series_position"] is not None]
    for status in ("reading", "paused"):
        for item in placed:
            if item["reading_status"] == status:
                return {"item": item, "current": True, "missing": None}

    def place(item):
        return series_number.sort_key(item["series_position"], item.get("series_label"))

    finished = [i for i in placed if i["reading_status"] == "read"]
    if not finished:
        return None
    last = max(finished, key=place)
    done_with = {place(i) for i in placed if i["reading_status"] in ("read", "dnf")}
    following = next((i for i in placed if place(i) > place(last) and place(i) not in done_with), None)
    if following is None:
        return None
    gaps = find_gaps([i["series_position"] for i in placed])
    missing = next((g for g in gaps if last["series_position"] < g < following["series_position"]), None)
    return {"item": following, "current": False, "missing": missing}


def series_list(db, *, name: str | None = None, q: str | None = None) -> list[dict]:
    """Every series in the library, largest first, with its items and metadata.

    `name` keeps only the series whose name, outer spaces trimmed, equals it,
    ignoring ASCII case. `q` keeps only the series whose name contains it as
    a literal substring, ignoring case in full Unicode (`str.casefold`, so
    `élan` finds `Élan`; the grouping below uses `series_names.key`, which
    folds ASCII only, so this search is looser than identity); it is applied
    in Python after grouping, not as SQL LIKE, which folds ASCII only and
    treats `%`/`_` as wildcards. A blank `name` or `q` counts as absent. Both
    callers, the /series page and the v1 API (`api_v1.py:618`, which
    deliberately takes no filter), keep the default and see every series.

    Each entry carries `book_family`: True when any of its items has a media
    type in `BOOK_MEDIA_TYPES`. The card offers Check and Watch only then (#263).
    `next_volume` is the scope user's own (`next_volume`), so it is never part of
    what the v1 API returns.
    """
    name = (name or "").strip() or None
    q = (q or "").strip() or None
    where = "WHERE i.series_name IS NOT NULL AND TRIM(i.series_name) != '' "
    params: list = []
    if name is not None:
        # TRIM: a legacy row stored with outer spaces still opens its page.
        where += "AND " + series_names.MATCH_SQL.format(col="i.series_name") + " "
        params.append(series_names.key(name))
    rows = db.execute(
        "SELECT i.id, i.title, i.authors, i.cover_path, i.series_name, "
        "i.series_position, i.series_label, i.owned, i.reading_status, i.media_type, "
        f"{lists.WISHLISTED_SQL} AS wishlisted "
        "FROM items_live i " + where +
        "ORDER BY i.series_name COLLATE NOCASE, "
        "i.series_position IS NULL, i.series_position, i.title COLLATE NOCASE",
        params,
    ).fetchall()
    meta_rows = {
        series_names.key(r["name"]): dict(r)
        for r in db.execute(
            "SELECT name, description, complete, hc_total, hc_missing, hc_checked_at, hc_books "
            "FROM series_meta_live"
        ).fetchall()
    }
    for meta in meta_rows.values():
        # A NULL hc_books is a check from before 0.113.0 stored the list, and
        # keeps its counts. A non-NULL value that fails the shape check reads
        # as never checked: no counts, no ✓ Complete — the same definition the
        # series page and Watch all use (#273).
        raw = meta.pop("hc_books")
        if raw is not None and series_completeness.parse_stored_books(raw) is None:
            meta["hc_total"] = meta["hc_missing"] = meta["hc_checked_at"] = None
    watches = {
        series_names.key(r["series_name"]): r["check_state"]
        for r in db.execute("SELECT series_name, check_state FROM release_watches_live").fetchall()
    }

    # One series is one TRIM + ASCII-NOCASE identity (`series_names.key`), the
    # same as every series route (#272). "Dune Saga", "dune saga" and
    # " Dune Saga " are one card; "Élan" and "élan" are two.
    series: dict[str, dict] = {}
    for r in rows:
        spelling = r["series_name"].strip(" ")
        entry = series.setdefault(
            series_names.key(spelling),
            {"name": spelling, "items": [], "_spellings": {}},
        )
        entry["_spellings"][spelling] = entry["_spellings"].get(spelling, 0) + 1
        entry["items"].append(dict(r))

    if q is not None:
        needle = q.casefold()
        series = {
            k: entry for k, entry in series.items()
            if needle in entry["name"].strip(" ").casefold()
        }

    for entry in series.values():
        # Display spelling: the most common variant, ties broken by binary sort
        # order so the choice is deterministic across runs.
        spellings = entry.pop("_spellings")
        entry["name"] = min(spellings.items(), key=lambda kv: (-kv[1], kv[0]))[0]

    for entry in series.values():
        # Natural order (3.9 < 3.10, 44 < 44a); stable, so the SQL title order
        # survives within equal keys.
        entry["items"].sort(
            key=lambda i: series_number.sort_key(i["series_position"], i.get("series_label"))
        )

    for entry in series.values():
        entry["owned_count"] = sum(1 for i in entry["items"] if i["owned"])
        entry["wishlist_count"] = sum(1 for i in entry["items"] if i["wishlisted"])
        entry["gaps"] = find_gaps([i["series_position"] for i in entry["items"]])
        entry["next_volume"] = next_volume(entry["items"])
        key = series_names.key(entry["name"])
        meta = meta_rows.get(key)
        entry["description"] = meta["description"] if meta else None
        entry["complete"] = meta["complete"] if meta else None
        entry["hc_total"] = meta["hc_total"] if meta else None
        entry["hc_missing"] = meta["hc_missing"] if meta else None
        entry["hc_checked_at"] = meta["hc_checked_at"] if meta else None
        entry["book_family"] = any(i["media_type"] in BOOK_MEDIA_TYPES for i in entry["items"])
        entry["watched"] = key in watches
        entry["watch_state"] = watches.get(key) or ""

    # Largest series first; ties alphabetical
    return sorted(series.values(), key=lambda s: (-len(s["items"]), s["name"].casefold()))
