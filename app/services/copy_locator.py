"""Read-only, exact-copy location context in the caller's read snapshot."""

MAX_ANCESTORS = 32


def context(db, item_id: int, copy_id: int) -> dict | None:
    """Never repair copies, infer a primary copy, or split a display path.

    BEGIN must precede the first read: sqlite3 does not start a snapshot for
    SELECT on its own. The window bounds output, not database work.
    """
    if not db.in_transaction:
        raise ValueError("Copy context requires a read transaction")
    copy = db.execute(
        "SELECT c.*, i.title FROM copies_live c JOIN items_live i ON i.id = c.item_id "
        "WHERE c.id = ? AND c.item_id = ?", (copy_id, item_id),
    ).fetchone()
    if copy is None:
        return None
    copy = dict(copy)
    ancestors, seen = [], set()
    location_id = copy["location_id"]
    complete = True
    while location_id is not None:
        if location_id in seen or len(ancestors) >= MAX_ANCESTORS:
            complete = False
            break
        seen.add(location_id)
        node = db.execute(
            "SELECT id, name, label, parent_id FROM locations_live WHERE id = ?",
            (location_id,),
        ).fetchone()
        if node is None:
            complete = False
            break
        ancestors.append(dict(node))
        location_id = node["parent_id"]
    location = ancestors[0] if ancestors else None
    window = []
    if location is not None:
        # This is exactly Arrange's null-last / position / title / copy order.
        # Even a tie or missing position stays explicit; it proves no sighting.
        window = [dict(row) for row in db.execute(
            "WITH ordered AS ("
            "SELECT c.id AS copy_id, c.item_id, c.copy_number, c.position_order, "
            "c.missing_since, i.title, "
            "ROW_NUMBER() OVER (ORDER BY "
            "CASE WHEN c.position_order IS NULL THEN 1 ELSE 0 END, "
            "c.position_order, i.title COLLATE NOCASE, c.copy_number, c.id) AS ordinal, "
            "COUNT(*) OVER (PARTITION BY c.position_order) AS position_count "
            "FROM copies_live c JOIN items_live i ON i.id = c.item_id "
            "WHERE c.location_id = ?) "
            "SELECT * FROM ordered WHERE ordinal BETWEEN "
            "(SELECT ordinal FROM ordered WHERE copy_id = ?) - 3 AND "
            "(SELECT ordinal FROM ordered WHERE copy_id = ?) + 3 ORDER BY ordinal",
            (location["id"], copy_id, copy_id),
        )]
    return {"copy": copy, "location": location, "ancestors": ancestors[::-1],
            "hierarchy_complete": complete, "window": window}
