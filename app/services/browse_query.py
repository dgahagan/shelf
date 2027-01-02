"""The Browse item query, declared once.

Three readers page through the same filtered item set: the Collection page's
first paint (`pages.browse`), its load-more and filter swaps (`/api/search`),
and the versioned JSON list (`/api/v1/items`). They share this module so a
filter, a sort or a column added here reaches all three — a copy per route is
how the API would silently ignore the next `BrowseFilter`.

The WHERE clause comes from the registry (`app/browse_filters.py`); this module
owns the column list, the sort keys and the pagination.
"""

from dataclasses import dataclass

from app import browse_filters
from app.services import borrowings
from app.services import lists
from app.services import tags as tags_svc
from app.services import word_search

# The name is trimmed of spaces only, as `series_names` does for the Series page.
_SERIES_NAME = "TRIM(COALESCE(i.series_name, ''))"

SORT_OPTIONS = {
    # Ranks by the search text (`_order`). With none, it is the newest first.
    "best": ("Best Match", "i.created_at DESC"),
    "newest": ("Most Recent", "i.created_at DESC"),
    "oldest": ("Oldest First", "i.created_at ASC"),
    "title_asc": ("Title A–Z", "i.title COLLATE NOCASE ASC"),
    "title_desc": ("Title Z–A", "i.title COLLATE NOCASE DESC"),
    "author": ("Author", "i.authors COLLATE NOCASE ASC, i.title COLLATE NOCASE ASC"),
    "year_desc": ("Year (Newest)", "(i.publish_year IS NULL), i.publish_year DESC, i.title COLLATE NOCASE ASC"),
    "year_asc": ("Year (Oldest)", "(i.publish_year IS NULL), i.publish_year ASC, i.title COLLATE NOCASE ASC"),
    "rating": ("Your Rating", "(i.rating IS NULL), i.rating DESC, i.title COLLATE NOCASE ASC"),
    # Items without a series last. The CASE keeps a number left on one of them
    # from ordering it.
    "series": (
        "Series",
        f"({_SERIES_NAME} = ''), {_SERIES_NAME} COLLATE NOCASE, "
        f"CASE WHEN {_SERIES_NAME} != '' "
        "THEN series_sort_text(i.series_position, i.series_label) END, "
        "i.title COLLATE NOCASE ASC",
    ),
}

# A search string longer than this is cut, so a pasted essay cannot become a
# slow LIKE scan.
MAX_QUERY_LENGTH = 200

# A hint below an empty result, not a second result list.
MAX_CLOSE_MATCHES = 12

# Every place the item sits: the seam (primary) plus each live copy's
# location, de-duplicated. To embed in a SELECT whose live items relation is
# aliased `i`; holds no braces, because `_ROW_SELECT` goes through `.format`.
# `location_name` stays the primary's alone, for readers that pair it with
# `location_id` (the v1 API).
# No derived table: SQLite before 3.54 cannot see the outer `i` from a
# subquery in FROM. Each location row appears once, so no DISTINCT is
# needed; ordering inside the aggregate needs SQLite 3.44+.
LOCATION_NAMES_SQL = (
    "(SELECT GROUP_CONCAT(l2.name, ', ' ORDER BY l2.id = i.location_id DESC, l2.name)"
    " FROM locations_live l2"
    " WHERE l2.id = i.location_id"
    " OR l2.id IN (SELECT c.location_id FROM copies_live c WHERE c.item_id = i.id))"
)

# One `?` (the overdue-days fallback, bound first) sits in the lent_overdue
# subquery; the caller's WHERE params follow it.
_ROW_SELECT = (
    "SELECT i.*, l.name as location_name, "
    + LOCATION_NAMES_SQL + " AS location_names, "
    "(SELECT b.name FROM checkouts_live c JOIN borrowers_live b ON c.borrower_id = b.id "
    " WHERE c.item_id = i.id AND c.checked_in IS NULL LIMIT 1) AS lent_to, "
    "(SELECT 1 FROM checkouts_live c WHERE c.item_id = i.id AND {overdue} LIMIT 1) AS lent_overdue, "
    "bw.lender AS borrowed_from, bw.due_date AS borrowed_due, bw.borrowed_on, bw.id IS NOT NULL AS borrowed, "
    "{borrowed_overdue} AS borrowed_overdue, "
    "{wishlisted} AS wishlisted "
    "FROM items_live i "
    "LEFT JOIN locations_live l ON i.location_id = l.id "
    # At most one row: idx_borrowings_open.
    "LEFT JOIN borrowings_live bw ON bw.item_id = i.id AND bw.returned_on IS NULL "
)


@dataclass(frozen=True)
class BrowsePage:
    rows: list
    total: int
    tags_by_item: dict


def read_values(query_params) -> dict:
    """The registry's filter values from a query string, `q` length-capped."""
    values = browse_filters.values_from(query_params)
    values["q"] = values["q"][:MAX_QUERY_LENGTH]
    return values


def read_browse_values(query_params) -> dict:
    """`read_values` for the Browse page: a search that names no sort is ranked.

    Not for `/api/v1` or a saved search, where no sort means "newest"."""
    values = read_values(query_params)
    if values["q"].strip() and not query_params.get("sort"):
        values["sort"] = "best"
    return values


def load_more_url(values: dict, page: int) -> str:
    """The address of a later page. It names the sort even when that is
    "newest", because a search that names none is ranked."""
    extra = [f"page={page}"]
    if values["q"].strip() and values["sort"] == "newest":
        extra.insert(0, "sort=newest")
    return "/api/search?" + browse_filters.querystring(values, extra=extra)


def order_clause(sort: str) -> str:
    """The ORDER BY body for a sort key; unknown keys fall back to newest.

    Every sort ends on `i.id`, so rows that tie on the sort key (two items
    added in the same second) keep one order across pages.
    """
    return SORT_OPTIONS.get(sort, SORT_OPTIONS["newest"])[1] + ", i.id ASC"


def _order(values: dict) -> tuple[str, list]:
    """The ORDER BY body for these filter values, and its params."""
    ranked = word_search.order(values.get("q", "")) if values.get("sort") == "best" else None
    return ranked or (order_clause(values.get("sort", "")), [])


def _row_select() -> str:
    # Function-local: checkouts is a router module, and importing it at
    # module level here would put routers in a service's import graph.
    from app.routers.checkouts import OVERDUE_CONDITION
    return _ROW_SELECT.format(overdue=OVERDUE_CONDITION, wishlisted=lists.WISHLISTED_SQL,
                              borrowed_overdue=borrowings.OVERDUE_CONDITION.replace("b.", "bw."))


def page(db, values: dict, *, page: int, per_page: int, contents: bool = True) -> BrowsePage:
    """One page of the filtered item set, with its total and tags.

    The caller opens the transaction: `db.execute("BEGIN")` first in its
    `with get_db()` block. `pages.browse`, `items.search_items` and the
    `/api/v1/items` list route do. Without it the count and the rows are two
    reads, and a write between them gives a total that does not match its
    rows. This function opens nothing, so it never leaves a transaction open
    on a caller that writes next.

    `contents` is `build_where`'s: whether the search reads the articles too.
    """
    from app.routers.checkouts import get_overdue_days

    where, params = browse_filters.build_where(values, contents=contents)
    offset = (max(page, 1) - 1) * per_page
    total = db.execute(
        f"SELECT COUNT(*) as c FROM items_live i {where}", params
    ).fetchone()["c"]
    order, order_params = _order(values)
    rows = db.execute(
        f"{_row_select()}{where} ORDER BY {order} LIMIT ? OFFSET ?",
        [get_overdue_days(db)] + params + order_params + [per_page, offset],
    ).fetchall()
    # Through the module: tests count the calls to prove one query per page.
    tags_by_item = tags_svc.tags_for_items(db, [row["id"] for row in rows])
    return BrowsePage(rows=rows, total=total, tags_by_item=tags_by_item)


def close_matches(db, values: dict) -> list:
    """For a search that found nothing: up to `MAX_CLOSE_MATCHES` items that
    have at least half of its words, best first.

    Every other filter still holds. They are not results: no count, page or
    bulk action includes them, and `/api/v1` does not return them."""
    near = word_search.near_condition(values["q"])
    if near is None:
        return []
    where, params = browse_filters.build_where(values, exclude="q")
    order, order_params = word_search.order(values["q"])
    return db.execute(
        "SELECT i.id, i.title, i.authors, i.media_type FROM items_live i "
        f"{where}{' AND' if where else 'WHERE'} {near[0]} ORDER BY {order} LIMIT ?",
        params + near[1] + order_params + [MAX_CLOSE_MATCHES],
    ).fetchall()


def random_id(db, values: dict) -> int | None:
    """The id of one live item drawn at random from the whole filtered set.

    One statement, so the caller opens no transaction (unlike `page()`). It
    ignores sort and view: they carry no WHERE. It lives here so a filter
    added to `app/browse_filters.py` reaches it with no edit. `items_live`
    carries household scope, trash and private visibility.
    """
    where, params = browse_filters.build_where(values)
    row = db.execute(
        f"SELECT i.id FROM items_live i {where} ORDER BY RANDOM() LIMIT 1", params
    ).fetchone()
    return row["id"] if row else None


def row_by_id(db, item_id: int):
    """One live item with the same columns a page row carries, or None."""
    from app.routers.checkouts import get_overdue_days

    return db.execute(
        f"{_row_select()}WHERE i.id = ?", [get_overdue_days(db), item_id]
    ).fetchone()
