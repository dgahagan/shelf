"""The series list — one query for the /series page and the v1 API."""
from app.config import BOOK_MEDIA_TYPES
from app.services import lists, series_number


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


def series_list(db, *, name: str | None = None, q: str | None = None) -> list[dict]:
    """Every series in the library, largest first, with its items and metadata.

    `name` keeps only the series whose name, outer spaces trimmed, equals it,
    ignoring ASCII case. `q` keeps only the series whose name contains it as
    a literal substring, ignoring case in full Unicode (`str.casefold`, the
    same key the grouping below uses, so `élan` finds `Élan`); it is applied
    in Python after grouping, not as SQL LIKE, which folds ASCII only and
    treats `%`/`_` as wildcards. A blank `name` or `q` counts as absent. Both
    callers, the /series page and the v1 API (`api_v1.py:618`, which
    deliberately takes no filter), keep the default and see every series.

    Each entry carries `book_family`: True when any of its items has a media
    type in `BOOK_MEDIA_TYPES`. The card offers Check and Watch only then (#263).
    """
    name = (name or "").strip() or None
    q = (q or "").strip() or None
    where = "WHERE i.series_name IS NOT NULL AND TRIM(i.series_name) != '' "
    params: list = []
    if name is not None:
        # TRIM: a legacy row stored with outer spaces still opens its page.
        where += "AND TRIM(i.series_name) = ? COLLATE NOCASE "
        params.append(name)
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
        r["name"]: dict(r)
        for r in db.execute(
            "SELECT name, description, complete, hc_total, hc_missing, hc_checked_at "
            "FROM series_meta_live"
        ).fetchall()
    }
    watches = {
        r["series_name"].casefold(): r["check_state"]
        for r in db.execute("SELECT series_name, check_state FROM release_watches_live").fetchall()
    }

    # Group by NOCASE identity, not raw spelling: series_meta.name, the rename
    # and disband endpoints, /api/series/check and the item detail page's
    # progress line are all case-insensitive, so grouping by raw spelling here
    # was the odd one out — it split "Dune Saga" / "dune saga" into two cards
    # that every other surface treats as one series.
    series: dict[str, dict] = {}
    for r in rows:
        entry = series.setdefault(
            r["series_name"].casefold(),
            {"name": r["series_name"], "items": [], "_spellings": {}},
        )
        entry["_spellings"][r["series_name"]] = entry["_spellings"].get(r["series_name"], 0) + 1
        entry["items"].append(dict(r))

    if q is not None:
        needle = q.casefold()
        series = {key: entry for key, entry in series.items() if needle in key}

    for entry in series.values():
        # Display spelling: the most common variant, ties broken by binary sort
        # order so the choice is deterministic across runs.
        spellings = entry.pop("_spellings")
        entry["name"] = min(spellings.items(), key=lambda kv: (-kv[1], kv[0]))[0]

    # series_meta.name is COLLATE NOCASE, so match case-insensitively here too
    meta_ci = {name.casefold(): meta for name, meta in meta_rows.items()}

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
        meta = meta_ci.get(entry["name"].casefold())
        entry["description"] = meta["description"] if meta else None
        entry["complete"] = meta["complete"] if meta else None
        entry["hc_total"] = meta["hc_total"] if meta else None
        entry["hc_missing"] = meta["hc_missing"] if meta else None
        entry["hc_checked_at"] = meta["hc_checked_at"] if meta else None
        key = entry["name"].casefold()
        entry["book_family"] = any(i["media_type"] in BOOK_MEDIA_TYPES for i in entry["items"])
        entry["watched"] = key in watches
        entry["watch_state"] = watches.get(key) or ""

    # Largest series first; ties alphabetical
    return sorted(series.values(), key=lambda s: (-len(s["items"]), s["name"].casefold()))
