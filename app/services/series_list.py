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


def held_volumes(items) -> list[float]:
    """The number of every volume in these rows, for `find_gaps`. An omnibus gives
    each volume it holds."""
    return [n for i in items for n in series_number.volumes(i["series_position"], i["series_label"])]


#: The kinds that share one set of numbers and one progress, in the order a card
#: asks them. The books come first because the page itself is about books. Music
#: and magazines carry no reading status, so they are never suggested.
_KINDS = (BOOK_MEDIA_TYPES, frozenset({"dvd"}), frozenset({"video_game"}),
          frozenset({"board_game"}), frozenset({"puzzle"}))


def next_volume(items: list[dict], kind=BOOK_MEDIA_TYPES) -> dict | None:
    """How far the reader is in one series, counting one kind of item only.

    `items` are the rows of one series, as `series_list` builds them, with the
    scope user's own `reading_status`. Items outside `kind` and items with no
    number are ignored: a film and a novel may share a series name and still
    count from 1 each. Text left in the number column by an old row is no number.
    An omnibus (`series_number.volumes`) is read at its first number, but it holds
    and finishes all of them: after "8, 15, 19" comes 9, and 15 is passed over
    later. An unread one is offered for each volume in it, never after itself.
    Returns None for a series that is not started or has
    nothing left to name, otherwise:

    `current`: the volume the reader is on, or None. The furthest one in
        progress wins. Without one it is the furthest paused volume, unless a
        finished volume equals, holds or passes it: reading on past a paused
        volume says it was left behind.
    `following`: every item at the first place after the furthest volume
        finished, in progress or paused, skipping a place where any item is
        finished, given up or in progress. Owned items come first, then
        wishlisted ones, then the rest. It is filled beside `current` too,
        because a list of books to pack (#324) needs the volume after the one
        being read.
    `missing`: the first whole number between the two that this kind has no item
        for, or None. Numbers below 1 are never missing, as in `find_gaps`.
    `at`: the number `following` stands at, or None. For an omnibus it can be a
        later one than its own `series_position`.
    """
    held = [
        (places, i) for i in items
        # Empty without a number, also for the text an old row can hold here.
        if i["media_type"] in kind
        and (places := series_number.places(i["series_position"], i["series_label"]))
    ]
    by_status: dict[str, list] = {"read": [], "reading": [], "paused": []}
    for book in held:
        if book[1]["reading_status"] in by_status:
            by_status[book[1]["reading_status"]].append(book)
    started = [book for books in by_status.values() for book in books]
    if not started:
        return None

    def place(book):
        return book[0][0][0]

    furthest = max(started, key=place)
    reached = place(furthest)
    finished = max(map(place, by_status["read"]), default=None)
    done_with = {key for places, _ in by_status["read"] for key, _ in places}
    paused = [book for book in by_status["paused"]
              if finished is None or (place(book) > finished and place(book) not in done_with)]
    current = max(by_status["reading"] or paused, key=place, default=(None, None))[1]

    done_with |= {key for places, i in held for key, _ in places
                  if i is current or i["reading_status"] in ("dnf", "reading")}
    ahead = [(key, number, i) for places, i in held for key, number in places
             if key > reached and key not in done_with]
    following: list[dict] = []
    missing = at = None
    if ahead:
        first, at = min((key, number) for key, number, _ in ahead)
        # Stable, so the shelf order (title) survives within equal keys.
        following = sorted((i for key, _, i in ahead if key == first),
                           key=lambda i: (not i["owned"], not i["wishlisted"]))
        numbers = {n for places, _ in held for _, n in places}
        number = max(1, math.floor(furthest[0][0][1]) + 1)
        while number in numbers:
            number += 1
        if number < at:
            missing = number
    if current is None and not following:
        return None
    return {"current": current, "following": following, "missing": missing, "at": at}


def card_volume(items: list[dict]) -> dict | None:
    """The one volume a series card names, or None: a dict of `item`, `current`,
    `missing`, `at` and `books`.

    The first of `_KINDS` with an answer gives it, so finished novels do not
    hide a film series the reader is in the middle of. `current` is True when
    `item` is the volume the reader is on, and `missing` and `at` are then None.
    `books` is True when the book kind gave the answer: a new book can replace any other.
    """
    for kind in _KINDS:
        found = next_volume(items, kind)
        if found is None:
            continue
        books = kind is BOOK_MEDIA_TYPES
        if found["current"] is not None:
            return {"item": found["current"], "current": True, "missing": None, "at": None, "books": books}
        return {"item": found["following"][0], "current": False, "missing": found["missing"],
                "at": found["at"], "books": books}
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
        books = series_completeness.parse_stored_books(raw) if raw is not None else None
        meta["hc_cut"] = series_completeness.is_cut(books)
        if raw is not None and books is None:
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
        entry["gaps"] = find_gaps(held_volumes(entry["items"]))
        entry["next_volume"] = card_volume(entry["items"])
        key = series_names.key(entry["name"])
        meta = meta_rows.get(key)
        entry["description"] = meta["description"] if meta else None
        entry["complete"] = meta["complete"] if meta else None
        entry["hc_total"] = meta["hc_total"] if meta else None
        entry["hc_missing"] = meta["hc_missing"] if meta else None
        entry["hc_cut"] = bool(meta and meta["hc_cut"])
        entry["hc_checked_at"] = meta["hc_checked_at"] if meta else None
        entry["book_family"] = any(i["media_type"] in BOOK_MEDIA_TYPES for i in entry["items"])
        entry["watched"] = key in watches
        entry["watch_state"] = watches.get(key) or ""

    # Largest series first; ties alphabetical
    return sorted(series.values(), key=lambda s: (-len(s["items"]), s["name"].casefold()))
