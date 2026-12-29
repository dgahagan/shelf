"""The series list — one query for the /series page and the v1 API."""
import math

from app.config import BOOK_MEDIA_TYPES
from app.services import lists, series_completeness, series_names, series_number


def find_gaps(positions: list) -> list[int]:
    """Missing integer positions between 1 and the highest whole-numbered
    position. Fractional positions (novellas: 2.5) are ignored for gap math."""
    ints = set()
    for p in positions:
        # The stored type: text that `float()` would read is still no number.
        if isinstance(p, (int, float)) and float(p).is_integer() and p >= 1:
            ints.add(int(p))
    if not ints:
        return []
    return [n for n in range(1, max(ints) + 1) if n not in ints]


#: The kinds that share one set of numbers and one progress, in the order a card
#: asks them. The books come first because the page itself is about books. Music
#: and magazines carry no reading status, so they are never suggested.
_KINDS = (BOOK_MEDIA_TYPES, frozenset({"dvd"}), frozenset({"video_game"}), frozenset({"board_game"}))


def next_volume(items: list[dict], kind=BOOK_MEDIA_TYPES) -> dict | None:
    """How far the reader is in one series, counting one kind of item only.

    `items` are the rows of one series, as `series_list` builds them, with the
    scope user's own `reading_status`. Items outside `kind` and items with no
    number are ignored: a film and a novel may share a series name and still
    count from 1 each. Text left in the number column by an old row is no number.
    Returns None for a series that is not started or has
    nothing left to name, otherwise:

    `current`: the volume the reader is on, or None. The furthest one in
        progress wins. Without one it is the furthest paused volume, unless a
        finished volume equals or passes it: reading on past a paused volume
        says it was left behind.
    `following`: every item at the first place after the furthest volume
        finished, in progress or paused, skipping a place where any item is
        finished or given up. Owned items come first, then wishlisted ones, then
        the rest. It is filled beside `current` too, because a list of books to
        pack (#324) needs the volume after the one being read.
    `missing`: the first whole number between the two that this kind has no item
        for, or None. Numbers below 1 are never missing, as in `find_gaps`.
    """
    placed = [
        (series_number.sort_key(i["series_position"], i.get("series_label")), i)
        for i in items
        # Not a NULL check: an old row can hold text here, which is no number.
        if series_number.display(i["series_position"], i.get("series_label")) is not None
        and i["media_type"] in kind
    ]
    by_status: dict[str, list] = {"read": [], "reading": [], "paused": []}
    for pair in placed:
        if pair[1]["reading_status"] in by_status:
            by_status[pair[1]["reading_status"]].append(pair)
    started = [pair for pairs in by_status.values() for pair in pairs]
    if not started:
        return None

    def place(pair):
        return pair[0]

    reached, furthest = max(started, key=place)
    finished = max((p for p, _ in by_status["read"]), default=None)
    paused = [pair for pair in by_status["paused"] if finished is None or pair[0] > finished]
    current = max(by_status["reading"] or paused, key=place, default=(None, None))[1]

    done_with = {p for p, i in placed if i["reading_status"] in ("read", "dnf")}
    ahead = [pair for pair in placed if pair[0] > reached and pair[0] not in done_with]
    following: list[dict] = []
    missing = None
    if ahead:
        first = min(p for p, _ in ahead)
        # Stable, so the shelf order (title) survives within equal keys.
        following = sorted((i for p, i in ahead if p == first),
                           key=lambda i: (not i["owned"], not i["wishlisted"]))
        numbers = {i["series_position"] for _, i in placed}
        number = max(1, math.floor(furthest["series_position"]) + 1)
        while number in numbers:
            number += 1
        if number < following[0]["series_position"]:
            missing = number
    if current is None and not following:
        return None
    return {"current": current, "following": following, "missing": missing}


def card_volume(items: list[dict]) -> dict | None:
    """The one volume a series card names, or None: `{"item", "current", "missing", "books"}`.

    The first of `_KINDS` with an answer gives it, so finished novels do not
    hide a film series the reader is in the middle of. `current` is True when
    `item` is the volume the reader is on, and `missing` is then None. `books` is
    True when the book kind gave the answer: a new book can replace any other.
    """
    for kind in _KINDS:
        found = next_volume(items, kind)
        if found is None:
            continue
        books = kind is BOOK_MEDIA_TYPES
        if found["current"] is not None:
            return {"item": found["current"], "current": True, "missing": None, "books": books}
        return {"item": found["following"][0], "current": False, "missing": found["missing"], "books": books}
    return None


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
    `next_volume` is `card_volume`'s answer, or None. It follows the scope user's
    own reading status, so it is never part of what the v1 API returns.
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
        entry["next_volume"] = card_volume(entry["items"])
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
