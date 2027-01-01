"""Cross-filter dropdown counts for Browse.

One function, shared by `/browse` and `/api/search`, so the numbers beside the
filter options cannot disagree between the first paint and the first swap. The
filters themselves are declared in `app/browse_filters.py`.
"""

from app import browse_filters, i18n
from app.config import UNREAD
from app.i18n import N_
from app.features import feature_enabled
from app.services import borrowings, digitization, disc_format, lists, puzzles, reading
from app.services.locations import SUBTREE_SQL, UNDER_CTE

# Display names for `items.source` in the Browse Source filter. The dropdown is
# built from the values actually present, so a source missing here still
# appears — under a title-cased fallback — rather than being unreachable.
SOURCE_LABELS = {
    "manual": N_("Manual"),
    "romm": "RomM",
    "komga": "Komga",
    "kavita": "Kavita",
    "audiobookshelf": "Audiobookshelf",
    "musicbrainz": "MusicBrainz",
    "hardcover": "Hardcover",
    "igdb": "IGDB",
    "tmdb": "TMDb",
    "issn": "ISSN",
    "openlibrary": "Open Library",
    "oszk": "OSZK NEKTÁR",
    "porbase": "PORBASE",
    "bne": "BNE",
    "bnf": "BnF",
    "neodb": "NeoDB",
    "google": "Google Books",
    "audible_import": N_("Audible import"),
    "photo_intake": N_("Photo Intake"),
    "store_queue": N_("Store Queue"),
    "csv_import": N_("CSV Import"),
}


# Players filter options (#167). One msgid per count, so a language can say
# "zu dritt" rather than "3 Spieler"; the last one also holds larger groups.
PLAYER_LABELS = {
    1: N_("Solo"),
    2: N_("2 players"),
    3: N_("3 players"),
    4: N_("4 players"),
    5: N_("5 players"),
    6: N_("6 players"),
    7: N_("7 players"),
    8: N_("8 players"),
    9: N_("9 players"),
    10: N_("10 or more players"),
}

# Labels name the bucket's own bounds (browse_filters.PLAY_TIME_BUCKETS), so a
# 60-minute game is not offered under two of them.
PLAY_TIME_LABELS = {
    "short": N_("Up to 30 min"),
    "medium": N_("31–60 min"),
    "long": N_("61–120 min"),
    "epic": N_("Over 2 hours"),
}


def source_label(key: str) -> str:
    """An `items.source` value as a person reads it — the Browse label, or
    the same title-cased fallback the Source dropdown uses."""
    label = SOURCE_LABELS.get(key)
    return i18n.gettext(label) if label else key.replace("_", " ").title()


def filter_counts(db, values: dict, total: int) -> dict:
    """Cross-filter dropdown counts: each group is build_where minus its own filter.

    `values` is the dict `browse_filters.values_from` produced; `total` is the
    row count for the *unexcluded* where-clause, which every caller has already
    run. Both `/browse` and `/api/search` render their dropdowns from this dict,
    so the numbers cannot disagree between the first paint and the first swap.
    """
    def _count_where(exclude):
        return browse_filters.build_where(values, exclude=exclude)

    type_where, type_params = _count_where(("media_type_filter", "media_types_filter"))
    type_counts = {
        row["media_type"]: row["c"]
        for row in db.execute(
            f"SELECT media_type, COUNT(*) as c FROM items_live i {type_where} GROUP BY media_type",
            type_params,
        ).fetchall()
    }
    type_total = sum(type_counts.values())

    own_where, own_params = _count_where("owned")
    own_row = db.execute(
        f"SELECT COALESCE(SUM(i.owned = 1), 0) AS o, COALESCE(SUM({lists.WISHLISTED_SQL}), 0) AS w, "
        f"COALESCE(SUM({lists.NEITHER_SQL}), 0) AS n FROM items_live i {own_where}",
        own_params,
    ).fetchone()
    owned_count, wishlist_count, neither_count = own_row["o"], own_row["w"], own_row["n"]

    loc_where, loc_params = _count_where("location_filter")
    _loc_join = " AND" if loc_where else " WHERE"
    with_below = values.get("include_sublocations") == "1"
    counts_by_location = location_counts(db, loc_where, loc_params, with_below)
    # What clearing the location yields. Never a sum of `counts_by_location`:
    # they overlap.
    all_locations_count = total
    if values["location_filter"]:
        all_locations_count = db.execute(
            f"SELECT COUNT(*) AS c FROM items_live i {loc_where}", loc_params
        ).fetchone()["c"]
    no_location_count = db.execute(
        f"SELECT COUNT(*) as c FROM items_live i {loc_where}{_loc_join} {browse_filters.UNLOCATED_SQL}",
        loc_params,
    ).fetchone()["c"]

    # `unread` depends on the group's own key, so it is one answer per group. The
    # number beside Unread takes in Want to read, which also has its own.
    rs_where, rs_params = _count_where("reading_status")
    status_groups = db.execute(
        f"SELECT i.reading_status, COUNT(*) AS c, SUM({browse_filters.HAS_STATUS_SQL}) AS with_status, "
        f"{reading.UNREAD_SQL} AS unread FROM items_live i {rs_where} GROUP BY i.reading_status",
        rs_params,
    ).fetchall()
    reading_status_counts = {row["reading_status"]: row["c"] for row in status_groups if row["reading_status"]}
    reading_status_counts[UNREAD] = sum(row["with_status"] for row in status_groups if row["unread"])

    src_where, src_params = _count_where("source_filter")
    _src_join = " AND" if src_where else " WHERE"
    source_counts = {
        row["source"]: row["c"]
        for row in db.execute(
            f"SELECT source, COUNT(*) as c FROM items_live i {src_where}"
            f"{_src_join} source IS NOT NULL AND source != '' "
            "GROUP BY source ORDER BY source",
            src_params,
        ).fetchall()
    }

    # Labels come only from saved, live attachments. Always include the provider
    # ID: distinct IDs may share the same normalized Shelf platform/name.
    romm_labels = {
        row["platform_id"]: f'{row["name"]} · {row["platform_id"]}'
        for row in db.execute(
            "SELECT rr.platform_id, MIN(COALESCE(NULLIF(gp.name, ''), "
            "NULLIF(i.platform, ''), 'RomM')) AS name "
            "FROM romm_records rr JOIN items_live i ON i.id = rr.item_id "
            "LEFT JOIN game_platforms gp ON gp.slug = i.platform "
            "WHERE rr.platform_id IS NOT NULL AND rr.platform_id != '' "
            "GROUP BY rr.platform_id ORDER BY name COLLATE NOCASE, rr.platform_id"
        )
    }
    romm_where, romm_params = _count_where("romm_platform")
    romm_counts = {
        row["platform_id"]: row["c"]
        for row in db.execute(
            "SELECT rr.platform_id, COUNT(DISTINCT i.id) AS c "
            "FROM romm_records rr JOIN items_live i ON i.id = rr.item_id "
            f"{romm_where} GROUP BY rr.platform_id", romm_params,
        )
    }
    active_romm = values.get("romm_platform", "")
    if active_romm and active_romm not in romm_labels:
        romm_labels[active_romm] = f"RomM · {active_romm}"

    locations = db.execute(
        "SELECT * FROM locations_live ORDER BY sort_order, name"
    ).fetchall()

    active_location, location_missing = _location_state(values["location_filter"], locations)
    copies_here = None
    if active_location and active_location != browse_filters.NO_LOCATION and not location_missing:
        copies_here = copies_at(db, values, int(active_location), with_below)

    # Whether the board game selects render at all: decided over the whole
    # library, not the filtered rows, so a swap that narrows to books keeps
    # the select in the page (with no options) instead of leaving a stale copy.
    has_players, has_play_time, has_disc_format, has_pieces = db.execute(
        "SELECT EXISTS(SELECT 1 FROM items_live WHERE min_players IS NOT NULL), "
        "EXISTS(SELECT 1 FROM items_live WHERE media_type = 'board_game' "
        "AND duration_mins IS NOT NULL), "
        "EXISTS(SELECT 1 FROM items_live WHERE media_type = 'dvd' "
        "AND disc_format IS NOT NULL), "
        "EXISTS(SELECT 1 FROM items_live WHERE media_type = 'puzzle' "
        "AND piece_count IS NOT NULL)"
    ).fetchone()
    disc_format_counts = _disc_format_counts(db, _count_where("disc_format"))
    has_digitization, digitization_counts = _digitization_state(
        db, values, _count_where("digitization"))
    player_counts = _player_counts(db, _count_where("players"))
    play_time_counts = _bucket_counts(
        db, _count_where("play_time"), browse_filters.PLAY_TIME_BUCKETS, "board_game", "duration_mins")
    piece_counts = _bucket_counts(
        db, _count_where("pieces"), puzzles.PIECE_BUCKETS, "puzzle", "piece_count")
    has_borrowed, borrowed_count = _borrowed_state(db, values, _count_where("borrowed"))
    active_players, players_missing = _players_state(values["players"], player_counts)

    return {
        "type_counts": type_counts,
        "type_total": type_total,
        "owned_count": owned_count,
        "wishlist_count": wishlist_count,
        "neither_count": neither_count,
        "location_counts": counts_by_location,
        "all_locations_count": all_locations_count,
        "no_location_count": no_location_count,
        "copies_here": copies_here,
        "has_sublocations": any(loc["parent_id"] is not None for loc in locations),
        "reading_status_counts": reading_status_counts,
        "source_counts": source_counts,
        "romm_platform_labels": romm_labels,
        "romm_platform_counts": romm_counts,
        "active_romm_platform": active_romm,
        # Translated here, not with _() in the template: its fallback there is a
        # query-string value, and _() would %-format and mark it safe.
        "source_labels": {key: i18n.gettext(label) for key, label in SOURCE_LABELS.items()},
        "locations": locations,
        "filtered_total": total,
        "active_type": browse_filters.effective_type(values),
        "active_single_type": values["media_type_filter"],
        "active_types": browse_filters.selected_types(values.get("media_types_filter", "")) or (),
        "active_owned": values["owned"],
        "active_location": active_location,
        "location_missing": location_missing,
        "active_include_sublocations": values.get("include_sublocations", ""),
        "active_reading_status": values["reading_status"],
        "active_source": values["source_filter"],
        "player_counts": player_counts,
        "has_player_filter": bool(has_players),
        "has_play_time_filter": bool(has_play_time),
        "play_time_counts": play_time_counts,
        "player_labels": {n: i18n.gettext(label) for n, label in PLAYER_LABELS.items()},
        "play_time_labels": {k: i18n.gettext(label) for k, label in PLAY_TIME_LABELS.items()},
        "active_players": active_players,
        "players_missing": players_missing,
        "active_play_time": values["play_time"],
        "has_pieces_filter": bool(has_pieces),
        "piece_counts": piece_counts,
        "piece_labels": {k: i18n.gettext(label) for k, label in puzzles.PIECE_LABELS.items()},
        "active_pieces": values["pieces"],
        "has_disc_format_filter": bool(has_disc_format),
        "disc_format_counts": disc_format_counts,
        "active_disc_format": values["disc_format"],
        "has_digitization_filter": has_digitization,
        "digitization_counts": digitization_counts,
        "active_digitization": values["digitization"],
        "has_borrowed_filter": has_borrowed,
        "borrowed_count": borrowed_count,
        "active_borrowed": values["borrowed"],
    }


def location_counts(db, where: str, params: list, with_below: bool) -> dict[int, int]:
    """{location id: items there}, or there and anywhere below `with_below`.

    One item counts once under every place a copy of it sits (and under its
    seam), matching `browse_filters.LOCATED_AT_SQL` and `LOCATED_BELOW_SQL`:
    the number beside a location is what selecting it yields, so the counts
    may sum past the total.
    """
    placed = (
        f"SELECT i.id AS item_id, i.location_id AS loc FROM items_live i {where}"
        " UNION"
        " SELECT i.id AS item_id, c.location_id AS loc FROM items_live i"
        f" JOIN copies_live c ON c.item_id = i.id {where}"
    )
    if with_below:
        sql = (
            f"{UNDER_CTE} SELECT under.root AS loc, COUNT(DISTINCT placed.item_id) AS c "
            f"FROM ({placed}) placed JOIN under ON under.id = placed.loc GROUP BY under.root"
        )
    else:
        sql = (
            f"SELECT loc, COUNT(DISTINCT item_id) AS c FROM ({placed}) "
            "WHERE loc IS NOT NULL GROUP BY loc"
        )
    return {row["loc"]: row["c"] for row in db.execute(sql, params + params).fetchall()}


def copies_at(db, values: dict, location_id: int, with_below: bool) -> int:
    """Live copies of the listed items that sit at the location, or below it
    `with_below`. An item placed only by its seam has no copy to count."""
    where, params = browse_filters.build_where(values)
    place = f"IN ({SUBTREE_SQL})" if with_below else "= ?"
    # `cp`, not `c`: the conditions use `c` inside their own subqueries.
    # `where` is never empty here, since a location is chosen.
    return db.execute(
        "SELECT COUNT(*) AS c FROM copies_live cp JOIN items_live i ON i.id = cp.item_id "
        f"{where} AND cp.location_id {place}",
        params + [location_id],
    ).fetchone()["c"]


def _location_state(value: str, locations) -> tuple[str, bool]:
    """(the value the Location select compares with, whether it names no place).

    The SQL casts the value to an integer, so `07` finds location 7; the select
    compares text, so the id is spelled the way the options spell it. Another
    id, or text that is no id, stays as it came and is flagged.
    """
    if not value or value == browse_filters.NO_LOCATION:
        return value, False
    try:
        number = int(value)
    except ValueError:
        return value, True
    if any(loc["id"] == number for loc in locations):
        return str(number), False
    return value, True


def _players_state(value: str, player_counts) -> tuple[str, bool]:
    """(the value the Players select compares with, whether it has no option).

    Read as the SQL reads it (`int()`), so `04` selects the 4 option. Text that
    is no number stays as it came: the filter matches nothing, and the control
    must still show it.
    """
    if not value:
        return value, False
    try:
        value = str(int(value))
    except ValueError:
        return value, True
    return value, int(value) not in player_counts


def _player_counts(db, where_params) -> dict[int, int]:
    """{player count: games playable with that many}, for the Players filter.

    Counted in Python over the (min, max) pairs: a game for 2-4 counts towards
    2, 3 and 4, which one GROUP BY cannot express. Only counts that some game
    reaches are offered, up to `MAX_PLAYERS_OPTION`, which also holds every
    larger group. Empty when no item has a player count, and the template
    then leaves the filter out.
    """
    where, params = where_params
    join = " AND" if where else " WHERE"
    rows = db.execute(
        # An older import could store a text or 1.5, which the column keeps.
        "SELECT i.min_players AS lo, CASE typeof(i.max_players) WHEN 'integer' "
        "THEN i.max_players ELSE i.min_players END AS hi "
        f"FROM items_live i {where}{join} typeof(i.min_players) = 'integer'",
        params,
    ).fetchall()
    top = browse_filters.MAX_PLAYERS_OPTION
    counts: dict[int, int] = {}
    for row in rows:
        lo, hi = max(1, row["lo"]), max(row["lo"], row["hi"])
        # A game for 12-20 belongs under the top option even though its range
        # starts above it, as the filter (`max >= top`) already says.
        for n in range(min(lo, top), min(hi, top) + 1):
            counts[n] = counts.get(n, 0) + 1
    return dict(sorted(counts.items()))


def _bucket_counts(db, where_params, buckets, media_type: str, column: str) -> dict[str, int]:
    """{bucket: items of the type in it}, in bucket order; empty when no item has
    the number. `browse_filters._bucket` is the filter these counts stand beside."""
    where, params = where_params
    join = " AND" if where else " WHERE"
    cases = []
    case_params: list = []
    for key, (low, high) in buckets.items():
        cond = []
        if low is not None:
            cond.append(f"i.{column} >= ?")
            case_params.append(low)
        if high is not None:
            cond.append(f"i.{column} <= ?")
            case_params.append(high)
        cases.append(f"COALESCE(SUM({' AND '.join(cond)}), 0) AS {key}")
    row = db.execute(
        f"SELECT COUNT(*) AS total, {', '.join(cases)} FROM items_live i {where}{join} "
        f"i.media_type = '{media_type}' AND i.{column} IS NOT NULL",
        case_params + params,
    ).fetchone()
    if not row["total"]:
        return {}
    return {key: row[key] for key in buckets}


def _disc_format_counts(db, where_params) -> dict[str, int]:
    """{filter value: films it finds} for the Disc format filter.

    One query, one SUM per value, each built from `disc_format.condition`, so
    a count and the filter it stands beside cannot disagree. A combo pack
    counts under each of its formats. Keyed `dvd`, `bluray`, `uhd`, `none`.
    """
    where, params = where_params
    cases = []
    case_params: list = []
    for value in (*disc_format.KEYS, disc_format.NONE):
        sql, sql_params = disc_format.condition(value)
        cases.append(f"COALESCE(SUM(CASE WHEN {sql} THEN 1 ELSE 0 END), 0) AS {value}")
        case_params.extend(sql_params)
    row = db.execute(
        f"SELECT {', '.join(cases)} FROM items_live i {where}", case_params + params
    ).fetchone()
    return {value: row[value] for value in (*disc_format.KEYS, disc_format.NONE)}


def _borrowed_state(db, values, where_params) -> tuple[bool, int]:
    """(whether the Borrowed select renders, how many items it finds).

    It shows for a filter in use, or, with Lending on, while the library has
    something borrowed. The condition is the filter's own, so the two agree.
    """
    if values["borrowed"] != "1" and not (feature_enabled("lending") and borrowings.has_open(db)):
        return False, 0
    where, params = where_params
    condition, _ = browse_filters.BY_NAME["borrowed"].condition("1")
    return True, db.execute(
        f"SELECT COUNT(*) FROM items_live i {where}{' AND' if where else ' WHERE'} {condition}", params
    ).fetchone()[0]


def _digitization_state(db, values, where_params) -> tuple[bool, dict[str, int]]:
    """(whether the Digitization select renders, {filter value: items it finds}).

    Neither query runs unless the filter is in use or the feature is on. The
    select shows for a filter in use, or, with the feature on, when the whole
    library owns a disc or tape. One query, one SUM per value, each built from
    `digitization.condition`, so a count and its filter cannot disagree.
    """
    in_use = bool(values["digitization"])
    if not (in_use or feature_enabled("digitization")):
        return False, {}
    where, params = where_params
    cases = []
    case_params: list = []
    keys = [value for value, _word in digitization.options()]
    for value in keys:
        sql, sql_params = digitization.condition(value)
        cases.append(f"COALESCE(SUM(CASE WHEN {sql} THEN 1 ELSE 0 END), 0) AS {value}")
        case_params.extend(sql_params)
    row = db.execute(
        f"SELECT {', '.join(cases)} FROM items_live i {where}", case_params + params
    ).fetchone()
    counts = {value: row[value] for value in keys}
    any_disc = " OR ".join(sql for sql, _ in map(digitization.condition, keys))
    shows = in_use or bool(db.execute(
        f"SELECT EXISTS(SELECT 1 FROM items_live i WHERE {any_disc})", case_params
    ).fetchone()[0])
    return shows, counts
