"""The Browse filter set, declared once.

Every Browse filter used to be written out in four places: the `hx-include`
lists in `browse.html` and `fragments/filter_counts_oob.html` (14 hand-written
lists, each of them "every filter except my own"), three hand-maintained
condition groups in `search_items`, and two name lists in `static/js/browse.js`.
Nothing kept them in sync, and the drift was invisible to unit tests — an
include-drop only shows up when a *second* filter changes after an OOB swap.
Five user-reported issues and nine changelog fixes came out of that gap.

This module is the single declaration. Everything else derives:

- `filter_includes(exclude=...)` renders the `hx-include` selector lists
  (registered as a Jinja global in `app/main.py`).
- `build_where(values, exclude=...)` builds the SQL for the main query *and*
  for each cross-filter count group — the group for filter X is simply the
  where-clause with X excluded.
- `client_config()` is serialised into the page as JSON for `browse.js`.
- `querystring(values)` builds the load-more URL.

Adding a filter means adding one `BrowseFilter` here.
"""

import re
from dataclasses import dataclass
from typing import Callable, Mapping, Sequence

from app import i18n
from app.i18n import N_
from app.config import MEDIA_TYPES, STATUS_MEDIA_TYPES, UNREAD
from app.row_ids import fits_sqlite_int
from app.services import digitization, disc_format, item_contents, lists, national, puzzles, reading, word_search
from app.services.locations import SUBTREE_SQL
from urllib.parse import quote

from markupsafe import Markup

#: Filter names become CSS attribute selectors and querystring keys, so they
#: are held to identifier syntax. `filter_includes` marks its output safe on
#: the strength of this check — without it, a name could inject markup.
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")

# A condition builder maps a filter's raw string value to the SQL fragment and
# bound parameters it contributes. Returning None means "contributes nothing"
# — used by presentation-only filters (sort, view) and by tri-state values.
ConditionBuilder = Callable[[str], "tuple[str, list] | None"]


#: A condition that matches no row, for a filter value that cannot address one.
_NEVER: "tuple[str, list]" = ("1 = 0", [])

MULTI_TYPE_FILTER = "media_types_filter"
TYPE_SELECTION_ERROR = N_("Choose distinct known media types, without combining single and multiple type filters.")


def selected_types(value: str) -> tuple[str, ...] | None:
    """Strict bounded CSV; None is invalid, () is the existing mixed catalogue."""
    if not value:
        return ()
    if len(value) > 512:
        return None
    values = value.split(",")
    if len(values) > len(MEDIA_TYPES) or len(values) != len(set(values)):
        return None
    if any(key not in MEDIA_TYPES for key in values):
        return None
    return tuple(key for key in MEDIA_TYPES if key in values)


def type_selection_error(values) -> str | None:
    multiple = values.get(MULTI_TYPE_FILTER, "")
    if selected_types(multiple) is None or (multiple and values.get("media_type_filter")):
        return TYPE_SELECTION_ERROR
    return None


def effective_type(values) -> str:
    types = selected_types(values.get(MULTI_TYPE_FILTER, ""))
    return types[0] if types and len(types) == 1 else values.get("media_type_filter", "")


def _media_types(value):
    types = selected_types(value)
    if not types:
        return _NEVER  # defensive: public readers reject invalid selections
    return "i.media_type IN (" + ",".join("?" for _ in types) + ")", list(types)


def _column(column: str, cast: Callable[[str], object] = str) -> ConditionBuilder:
    """Equality against one column.

    A value that will not cast matches nothing, which is the answer a valid
    but unused id already gives: `?location_filter=abc` and
    `?location_filter=999` both render an empty grid rather than an error.
    Query strings are shareable and bookmarkable, so a hand-edited one must
    not 500 — and both `/browse` and `/api/search` build their WHERE clause
    here, so guarding the cast covers both routes and every future `cast=`
    filter at once.

    Note it must be `_NEVER`, not `None`. Returning `None` means "contributes
    nothing" and drops the condition, which matches *everything* — the filter
    chip would say the view is narrowed to a location while the grid showed
    the whole collection.
    """
    def build(value):
        try:
            cast_value = cast(value)
        except (TypeError, ValueError):
            return _NEVER
        # Range-checked separately: the cast succeeds for an over-large id and
        # then blows up in the driver, two layers further out.
        if isinstance(cast_value, int) and not fits_sqlite_int(cast_value):
            return _NEVER
        return f"{column} = ?", [cast_value]
    return build


#: `location_filter` value that selects items with no location at all. Not an
#: id, so it cannot collide with one; it is the same spelling `owned` uses for
#: its "neither" arm.
NO_LOCATION = "none"


#: An item is *at* a location when its seam names it or any live copy sits
#: there. The seam alone names the primary copy only, so a second copy on
#: another shelf was invisible under that shelf's filter. The seam stays in
#: the test for items with no copy row (the wishlist rows the backfill left).
LOCATED_AT_SQL = (
    "(i.location_id = ? OR EXISTS (SELECT 1 FROM copies_live c "
    "WHERE c.item_id = i.id AND c.location_id = ?))"
)

#: `LOCATED_AT_SQL` for a location or any place below it. Binds the id twice.
#: `IN`, not a join, so an item matches once however many of its copies do.
LOCATED_BELOW_SQL = (
    f"(i.location_id IN ({SUBTREE_SQL}) OR i.id IN (SELECT c.item_id FROM copies_live c "
    f"WHERE c.location_id IN ({SUBTREE_SQL})))"
)

#: An item with no location anywhere: neither the seam nor any live copy.
UNLOCATED_SQL = (
    "(i.location_id IS NULL AND NOT EXISTS (SELECT 1 FROM copies_live c "
    "WHERE c.item_id = i.id AND c.location_id IS NOT NULL))"
)


def _location(value):
    """A location id, or `none` for items that have no location (the ones to
    pick when tagging a library's locations after the fact). Matches by every
    copy's location, not only the primary's — see `LOCATED_AT_SQL`."""
    if value == NO_LOCATION:
        return UNLOCATED_SQL, []
    built = _column("i.location_id", cast=int)(value)
    if built == _NEVER:
        return _NEVER
    return LOCATED_AT_SQL, built[1] * 2


def _location_or_below(value):
    """`_location`, widened to the places below the chosen one. `none` and a
    value that addresses no location keep the answer `_location` gives."""
    sql, params = _location(value)
    if sql != LOCATED_AT_SQL:
        return sql, params
    return LOCATED_BELOW_SQL, params


def item_search(value):
    """The typed text as it is in one of the columns, or every main word of it in
    any order (`word_search`). The first half stays whatever the second becomes:
    it finds an ISBN by its middle and a title in any script."""
    like = f"%{value}%"
    sql, params = (
        "(i.title LIKE ? OR i.authors LIKE ? OR i.isbn LIKE ? OR i.narrator LIKE ? OR i.asin LIKE ?"
        " OR i.original_title LIKE ? OR i.upc LIKE ?)",
        [like, like, like, like, like, like, like],
    )
    words = word_search.condition(value)
    if words is None:
        return sql, params
    return f"({sql} OR ({words[0]}))", params + words[1]


def _search(value):
    """`item_search`, or an article in the contents of the item. An issue found by an
    article alone says which one (`item_contents.matches`), so a reader that cannot
    show that asks `item_search`: the API and the search in the other libraries."""
    sql, params = item_search(value)
    contents, contents_params = item_contents.condition(value)
    return f"({sql} OR {contents})", params + contents_params


def _owned(value):
    # Four values: "" (all), "1" (owned), "0" (wishlist), "none" (neither).
    # The filter's name and URL contract are unchanged for the first three,
    # but `owned = 0` no longer means "wishlist" — membership lives in
    # `list_items` (#125), so the "0" arm reads the list and "none" reads its
    # negation. "1" is still possession. None binds a parameter, so the
    # condition and its params are built together — which is the whole
    # reason this returns both.
    if value == "1":
        return "i.owned = 1", []
    if value == "0":
        return lists.WISHLISTED_SQL, []
    if value == "none":
        return lists.NEITHER_SQL, []
    return None


def _lent_out(value):
    if value != "1":
        return None
    return "i.id IN (SELECT item_id FROM checkouts_live WHERE checked_in IS NULL)", []


def _borrowed(value):
    """What the library has from somebody else now (#368), owned too or not."""
    if value != "1":
        return None
    return "i.id IN (SELECT item_id FROM borrowings_live WHERE returned_on IS NULL)", []


def _tag(value):
    return (
        "i.id IN (SELECT it.item_id FROM item_tags it "
        "JOIN tags_live t ON it.tag_id = t.id WHERE t.name = ?)",
        [value],
    )


def _author(value):
    """One author from the index (#117b) — an id, cast exactly as
    `location_filter` is, so a hand-edited or stale value gives an empty grid
    rather than a 500 (#40). `i` is already `items_live`, so a trashed item
    cannot match whatever its index rows say."""
    built = _column("ia.author_id", cast=int)(value)
    if built == _NEVER:
        return _NEVER
    return (
        "EXISTS (SELECT 1 FROM item_authors ia "
        "WHERE ia.item_id = i.id AND ia.author_id = ?)",
        built[1],
    )


def _romm_platform(value):
    # EXISTS, not a join: several ROM files can belong to one catalogue item.
    # IDs are provider text, not Shelf's normalized game-platform slugs.
    return (
        "EXISTS (SELECT 1 FROM romm_records rr "
        "WHERE rr.item_id = i.id AND rr.platform_id = ?)", [value],
    )


#: The largest player count the Players filter offers as its own option.
#: A game "for 2-99" would otherwise add a hundred options.
MAX_PLAYERS_OPTION = 10

#: Play-time buckets for board games: value -> (lowest, highest) minutes,
#: both inclusive; None is open-ended. Ordered as the dropdown shows them.
PLAY_TIME_BUCKETS: dict[str, tuple[int | None, int | None]] = {
    "short": (None, 30),
    "medium": (31, 60),
    "long": (61, 120),
    "epic": (121, None),
}


def _players(value):
    """Board games playable with exactly this many people (#167).

    A game with no maximum on record is taken to play with its minimum only,
    which is what BGG's `maxplayers=0` ("unknown") is closest to. The top
    option (`MAX_PLAYERS_OPTION`) means "this many or more", so a party game
    for 4-20 answers a request for a large group.
    """
    try:
        n = int(value)
    except (TypeError, ValueError):
        return _NEVER
    if n < 1 or n > MAX_PLAYERS_OPTION:
        return _NEVER
    if n == MAX_PLAYERS_OPTION:
        return "COALESCE(i.max_players, i.min_players) >= ?", [n]
    return (
        "i.min_players IS NOT NULL AND i.min_players <= ? "
        "AND COALESCE(i.max_players, i.min_players) >= ?",
        [n, n],
    )


def _bucket(bucket, media_type: str, column: str):
    """Items of one type whose number falls in a `(lowest, highest)` range."""
    if bucket is None:
        return _NEVER
    low, high = bucket
    sql = [f"i.media_type = '{media_type}'", f"i.{column} IS NOT NULL"]
    params: list = []
    if low is not None:
        sql.append(f"i.{column} >= ?")
        params.append(low)
    if high is not None:
        sql.append(f"i.{column} <= ?")
        params.append(high)
    return "(" + " AND ".join(sql) + ")", params


def _play_time(value):
    """Board games whose play time falls in one bucket. Only board games:
    `duration_mins` also holds a film's or an audiobook's running time,
    which nobody means by "a game for half an hour"."""
    return _bucket(PLAY_TIME_BUCKETS.get(value), "board_game", "duration_mins")


def _pieces(value):
    """Jigsaw puzzles whose piece count falls in one range (#339). A count left
    on an item whose type changed says nothing."""
    return _bucket(puzzles.PIECE_BUCKETS.get(value), "puzzle", "piece_count")


def _disc_format(value):
    """Films on one disc format, or with none recorded. A value that names no
    format matches nothing, so a hand-edited address cannot widen the list."""
    return disc_format.condition(value) or _NEVER


def _digitization(value):
    """Owned discs and tapes in one digitization state, or still to do. A value
    that names no state matches nothing. It reads the item's own columns, so
    it applies with the feature off, as a saved link still should."""
    return digitization.condition(value) or _NEVER


#: The types that carry a status. `unread` needs it, or every CD would be unread.
HAS_STATUS_SQL = "i.media_type IN ({})".format(
    ", ".join(f"'{t}'" for t in MEDIA_TYPES if t in STATUS_MEDIA_TYPES))


def _reading_status(value):
    """One stored status, or `unread`. Another value matches nothing, as in a
    Shelf without `unread` that opens an address or a saved search naming it."""
    if value == UNREAD:
        return f"({HAS_STATUS_SQL} AND {reading.UNREAD_SQL})", []
    return "i.reading_status = ?", [value]


def _rating(value):
    """Your rating: `1`-`5` means "at least N stars" (half-stars are stored
    doubled, so N stars is `2 * N`), `none` means unrated. `i.rating` is the
    scope user's own, from `items_live`. Anything else contributes nothing —
    a hand-edited query string must not 500 or empty the grid."""
    if value == "none":
        return "i.rating IS NULL", []
    if value in ("1", "2", "3", "4", "5"):
        return "i.rating >= ?", [2 * int(value)]
    return None


def _language(value):
    """Every stored spelling of one language: `ga` also finds `gle`. Takes the
    key itself, so a caller that skips `values_from` gets the same rows. The
    menu's own function does the grouping, so the two cannot disagree. A code
    Shelf cannot name is its own key, so it still matches exactly."""
    return "book_lang_key(i.language) = ?", [national.book_lang_key(value)]


@dataclass(frozen=True)
class BrowseFilter:
    """One Browse filter, in every form the app needs it.

    `name` is the control name, the querystring key and the `hx-include`
    selector all at once — they were always required to match, and now they
    cannot diverge.
    """

    name: str
    #: Chip label prefix in the UI. Empty means the value speaks for itself
    #: (Owned, Lent out), which browse.js uses to decide the label format.
    prefix: str = ""
    #: The control's name for a screen reader (`filter_label`), where `prefix` is
    #: empty. A filter with a chip must have one of the two.
    label: str = ""
    #: The value that means "not filtering". `sort` defaults to newest, so a
    #: sort of "newest" is inactive and stays out of the URL.
    default: str = ""
    #: None for presentation-only filters (sort, view) that participate in the
    #: querystring and hx-include but never narrow the result set.
    condition: ConditionBuilder | None = None
    #: Used in place of `condition` while an active filter names this one in
    #: its `widens`.
    widened: ConditionBuilder | None = None
    #: The filter this one widens. Such a filter narrows nothing itself and
    #: has no `condition`.
    widens: str = ""
    #: Render a removable chip when active. False for `view`, which is a
    #: hidden control carrying the grid/list mode — real state, but not
    #: something the user thinks of as a filter.
    chip: bool = True
    #: What "clear all filters" sets this to. Defaults to `default`, so `sort`
    #: correctly returns to newest rather than empty. `None` means leave it
    #: alone — clearing filters must not throw away the chosen view mode.
    clear_to: str | None = ""
    #: Whether browse.js mirrors this into the address bar and sessionStorage.
    #: False for `view`, whose authoritative store is localStorage
    #: (`shelf-view`); it rides along to the server so the right template is
    #: rendered, but writing it to the URL would leave a bare /browse showing
    #: `?view=grid` forever and would never clear the session entry.
    in_url: bool = True

    def __post_init__(self):
        if not _NAME_RE.match(self.name):
            raise ValueError(
                f"Browse filter name {self.name!r} is not a plain identifier. "
                "Names are interpolated into CSS attribute selectors that "
                "filter_includes() marks HTML-safe, so they must match "
                f"{_NAME_RE.pattern}."
            )
        if self.chip and not (self.prefix or self.label or self.widens):
            raise ValueError(f"Browse filter {self.name!r} needs a prefix or a label.")

    def is_active(self, value) -> bool:
        return bool(value) and value != self.default


# Order is the order the querystring and the filter chips are written in —
# user-visible in the URL bar. SQL condition order follows from it and is
# immaterial (AND commutes, and each condition's params travel with it).
FILTERS: tuple[BrowseFilter, ...] = (
    BrowseFilter("q", prefix=N_("Search"), condition=_search),
    BrowseFilter("media_type_filter", prefix=N_("Type"), condition=_column("i.media_type")),
    BrowseFilter(MULTI_TYPE_FILTER, prefix=N_("Types"), condition=_media_types),
    BrowseFilter("source_filter", prefix=N_("Source"), condition=_column("i.source")),
    BrowseFilter("romm_platform", prefix=N_("RomM platform"), condition=_romm_platform),
    BrowseFilter("location_filter", prefix=N_("Location"), condition=_location,
                 widened=_location_or_below),
    # A checkbox: its only active value is "1" (see `values_from`).
    BrowseFilter("include_sublocations", widens="location_filter"),
    BrowseFilter("sort", prefix=N_("Sort"), default="newest", clear_to="newest"),
    BrowseFilter("reading_status", prefix=N_("Status"), condition=_reading_status),
    BrowseFilter("rating", prefix=N_("Rating"), condition=_rating),
    BrowseFilter("owned", label=N_("Owned"), condition=_owned),
    BrowseFilter("lent_out", label=N_("Lent Out"), condition=_lent_out),
    BrowseFilter("borrowed", label=N_("Borrowed"), condition=_borrowed),
    BrowseFilter("tag", prefix=N_("Tag"), condition=_tag),
    # Set from an item page's author link; a hidden control, since hundreds
    # of authors make no usable dropdown. The chip shows the author's name
    # (the control's data-label), never the id.
    BrowseFilter("author_filter", prefix=N_("Author"), condition=_author),
    BrowseFilter("language", prefix=N_("Language"), condition=_language),
    # Board games (#167): who can play, and for how long.
    BrowseFilter("players", prefix=N_("Players"), condition=_players),
    BrowseFilter("play_time", prefix=N_("Play time"), condition=_play_time),
    BrowseFilter("pieces", prefix=N_("Pieces"), condition=_pieces),
    BrowseFilter("disc_format", prefix=N_("Disc format"), condition=_disc_format),
    BrowseFilter("digitization", prefix=N_("Digitization"), condition=_digitization),
    # `view` is the odd one: client-owned state (localStorage) that is sent to
    # the server so it can pick the grid or list template. It is not a filter
    # the user clears, chips, or reads out of the URL — hence all three opt-outs.
    BrowseFilter("view", chip=False, clear_to=None, in_url=False),
)

BY_NAME: Mapping[str, BrowseFilter] = {f.name: f for f in FILTERS}

FILTER_NAMES: tuple[str, ...] = tuple(f.name for f in FILTERS)


#: Parameters that ride with every Browse request and are not filters: a scope,
#: not a narrowing. They never enter FILTERS, build_where, querystring, the
#: counts or the client config; `filter_includes` only adds them to each
#: control's `hx-include`.
RIDERS: tuple[str, ...] = ("all_libraries",)


def _excluded(exclude) -> frozenset:
    if exclude is None:
        return frozenset()
    if isinstance(exclude, str):
        return frozenset({exclude})
    return frozenset(exclude)


def filter_includes(exclude=None, *, riders=True) -> Markup:
    """The `hx-include` selector list for a control, minus its own name.

    A control must not include itself: htmx already serialises the element the
    request originates from, and listing it twice sends the value twice.

    Marked HTML-safe so the single quotes render as quotes rather than
    `&#39;`. Safe because every name is validated against `_NAME_RE` when the
    filter is constructed — nothing here comes from a request.

    `riders` appends each name in `RIDERS`; the rider's own control passes
    `riders=False` so it does not include itself.
    """
    names = _excluded(exclude)
    unknown = names - set(BY_NAME)
    if unknown:
        raise KeyError(
            f"filter_includes(exclude={sorted(names)!r}) names no such filter: "
            f"{sorted(unknown)!r}. Filters are declared in app/browse_filters.py."
        )
    selectors = [f"[name='{f.name}']" for f in FILTERS if f.name not in names]
    if riders:
        selectors += [f"[name='{r}']" for r in RIDERS]
    return Markup(",".join(selectors))


def filter_label(name: str) -> str:
    """The accessible name of a filter's control, in the reader's language.

    Every `<select>` and search field of a filter carries it as `aria-label`, in
    the page and in the out-of-band copy alike. It is not a chip label.
    """
    f = BY_NAME[name]
    return i18n.gettext(f.prefix or f.label)


def build_where(values: Mapping[str, str], exclude=None, *, contents: bool = True) -> "tuple[str, list]":
    """Build a WHERE clause from filter values, optionally dropping some.

    Excluding a filter is how each dropdown's cross-filter counts are built:
    the location counts are "everything except the location filter", so the
    numbers next to each location say what selecting it would yield.
    Excluding a widening filter leaves the filter it widens at its own
    `condition`.

    With `contents=False` the search leaves out the contents of the items.

    Returns ``("WHERE a AND b", params)`` or ``("", [])`` when nothing is
    active — the empty string is what the callers interpolate.
    """
    skip = _excluded(exclude)
    conditions: list[str] = []
    params: list = []
    widened = {
        f.widens for f in FILTERS
        if f.widens and f.name not in skip and f.is_active(values.get(f.name, ""))
    }
    for f in FILTERS:
        if f.name in skip or f.condition is None:
            continue
        value = values.get(f.name, "")
        if not f.is_active(value):
            continue
        condition = f.widened if f.widened and f.name in widened else f.condition
        if condition is _search and not contents:
            condition = item_search
        built = condition(value)
        if built is None:
            continue
        sql, sql_params = built
        conditions.append(sql)
        params.extend(sql_params)
    if not conditions:
        return "", []
    return "WHERE " + " AND ".join(conditions), params


def values_from(query_params: Mapping[str, str]) -> dict:
    """Read every declared filter out of a request's query string.

    Missing keys become the filter's default, so callers can index the result
    without `.get()` and a new filter needs no route-signature change. Values
    stay raw strings — parsing belongs to each filter's condition builder.
    Three are rewritten: `language` to its key, `include_sublocations` to
    empty unless it is `1`, and `media_types_filter` to its canonical order
    (or to an invalid marker when the request contradicts itself).
    """
    values = {f.name: query_params.get(f.name, f.default) or f.default for f in FILTERS}
    # The option list holds keys: an old ?language=gle must select one, or the next change drops it.
    values["language"] = national.book_lang_key(values["language"])
    if values["include_sublocations"] != "1":
        values["include_sublocations"] = ""  # a hand-edited value leaves no chip and no URL entry
    # Native <select multiple> forms submit repeated values. Only this new
    # HTML control accepts that shape; v1 still refuses every repeated key.
    getlist = getattr(query_params, "getlist", None)
    raw = getlist(MULTI_TYPE_FILTER) if getlist else [values.get(MULTI_TYPE_FILTER, "")]
    if len(raw) > 1:
        if len(raw) > len(MEDIA_TYPES) or any(key not in MEDIA_TYPES for key in raw):
            values[MULTI_TYPE_FILTER] = "!"  # invalid, never repair to a wider set
        else:
            values[MULTI_TYPE_FILTER] = ",".join(raw)
    elif raw == [""] and MULTI_TYPE_FILTER in query_params:
        values[MULTI_TYPE_FILTER] = "!"  # an explicit empty CSV is not a selection
    if values[MULTI_TYPE_FILTER] and getlist and any(getlist("media_type_filter")):
        values[MULTI_TYPE_FILTER] = "!"  # do not hide a conflicting earlier duplicate
    types = selected_types(values.get(MULTI_TYPE_FILTER, ""))
    if types is not None:
        values[MULTI_TYPE_FILTER] = ",".join(types)
    return values


def has_active_filters(values: Mapping[str, str]) -> bool:
    """True if any *narrowing* filter is set — sort and view don't count.

    Drives the "clear filters" affordance. The hand-written version of this
    check omitted `language`, so a language-only filter offered no way out.
    """
    return any(
        f.condition is not None and f.is_active(values.get(f.name, ""))
        for f in FILTERS
    )


def querystring(values: Mapping[str, str], extra: Sequence[str] = ()) -> str:
    """Querystring for the load-more URL, in FILTERS order.

    Filters with `in_url=False` are left out. Today that is `view` alone, and
    the reason is that this URL is rendered once, server-side, when page 1 is
    built — a copy of `view` baked into it goes stale the moment the user
    toggles grid/list, while the load-more sentinel's
    `hx-include="[name='view']"` reads the live hidden input on every request.
    Emitting both put `view` on the wire twice and left which one won resting
    on two unrelated behaviours: htmx appends included params last, and
    Starlette's `QueryParams.get()` returns the last duplicate (G8). It
    resolved correctly, by luck rather than by design. One live copy, no luck.

    Every value is quoted, so a new filter cannot forget it. An unquoted `&`,
    `#` or `+` in a search would cut or change what page two asks for.
    """
    parts = []
    for f in FILTERS:
        value = values.get(f.name, "")
        if not f.in_url or not f.is_active(value):
            continue
        parts.append(f"{f.name}={quote(str(value))}")
    parts.extend(extra)
    return "&".join(parts)


def client_config() -> list[dict]:
    """What `static/js/browse.js` needs, serialised into the page as JSON.

    CSP forbids inline executable script, so this ships in a
    `<script type="application/json">` block rather than as a JS literal.
    """
    return [
        {
            "name": f.name,
            "prefix": i18n.gettext(f.prefix),
            "default": f.default,
            "chip": f.chip,
            "clearTo": f.clear_to,
            "inUrl": f.in_url,
        }
        for f in FILTERS
    ]
