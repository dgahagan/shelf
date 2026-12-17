"""What the page of one location shows, read in the caller's snapshot.

Every number is the one its Browse link then shows, so the conditions come
from `browse_filters` and `browse_counts`. Write no second version here.
"""

from app import browse_filters
from app.services import browse_counts, locations


def _numbers(db, location_id: int, with_below: bool) -> dict:
    """Items and copies at the location, or there and below it."""
    query = {"location_filter": str(location_id)}
    if with_below:
        query["include_sublocations"] = "1"
    values = browse_filters.values_from(query)
    where, params = browse_filters.build_where(values)
    items = db.execute(
        f"SELECT COUNT(*) AS c FROM items_live i {where}", params
    ).fetchone()["c"]
    return {"items": items,
            "copies": browse_counts.copies_at(db, values, location_id, with_below)}


def overview(db, location_id: int) -> dict | None:
    """The page's context, or None when the id names no live location.

    The caller opens the transaction before its first read (G228): the numbers
    must describe one moment. `below` is None without sublocations.
    """
    if not db.in_transaction:
        raise ValueError("A location page requires a read transaction")
    nodes, complete = locations.ancestors(db, location_id)
    if not nodes:
        return None
    children = locations.children(db, location_id)
    if children:
        counts = browse_counts.location_counts(db, "", [], True)
        for child in children:
            child["items"] = counts.get(child["id"], 0)
    return {
        "location": nodes[-1],
        "ancestors": nodes[:-1],
        "hierarchy_complete": complete,
        "here": _numbers(db, location_id, False),
        "below": _numbers(db, location_id, True) if children else None,
        "children": children,
    }
