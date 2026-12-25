"""Hierarchical physical-location helpers (upstream issue #98).

`locations.name` remains Shelf's backwards-compatible display value and stores
the full path. `label` is the node's own name and `parent_id` carries the
actual hierarchy. Keeping the denormalised full path means existing item,
archive, browse and select-box code continues to show an unambiguous location
without every caller needing to understand the tree at once.
"""

import sqlite3

from app import household, i18n


#: One location and everything below it, by `parent_id` and never by path text.
#: Binds one id; an id that names no live location selects nothing. `UNION`,
#: not `UNION ALL`: dropping repeated ids is what ends the walk when a restored
#: file holds a parent cycle.
SUBTREE_SQL = (
    "WITH RECURSIVE below(id) AS ("
    "SELECT id FROM locations_live WHERE id = ? "
    "UNION "
    "SELECT l.id FROM locations_live l JOIN below b ON l.parent_id = b.id"
    ") SELECT id FROM below"
)

#: Every (root, id) pair where `id` is `root` or a place below it, as the CTE
#: `under` for a query to open with. Binds nothing. `UNION` for the same reason.
UNDER_CTE = (
    "WITH RECURSIVE under(root, id) AS ("
    "SELECT id, id FROM locations_live "
    "UNION "
    "SELECT u.root, l.id FROM locations_live l JOIN under u ON l.parent_id = u.id"
    ")"
)

#: How many places `ancestors` walks before it gives up.
MAX_ANCESTORS = 32


class LocationError(ValueError):
    """Base class for location-tree validation failures."""


class LocationNotFound(LocationError):
    pass


class DuplicateLocation(LocationError):
    pass


class InvalidLocationParent(LocationError):
    pass


class LocationHasChildren(LocationError):
    pass


def _node_label(row) -> str:
    """Return a migrated node label, falling back for legacy/raw inserts."""
    return row["label"] or row["name"]


def _sibling_key(row) -> tuple:
    """The set order of the places inside one parent."""
    return (row["sort_order"], _node_label(row).casefold(), row["id"])


def _row(db, location_id: int):
    row = db.execute(
        "SELECT id, name, label, parent_id, sort_order FROM locations_live WHERE id = ?",
        (location_id,),
    ).fetchone()
    if not row:
        raise LocationNotFound(i18n.gettext("Location not found"))
    return row


def _parent(db, parent_id: int | None):
    if parent_id is None:
        return None
    return _row(db, parent_id)


def _full_name(parent, label: str) -> str:
    return f"{parent['name']} / {label}" if parent else label


def _duplicate_exists(db, label: str, parent_id: int | None,
                      *, exclude_id: int | None = None) -> bool:
    sql = (
        "SELECT 1 FROM locations_live "
        "WHERE parent_id IS ? "
        "AND lower(COALESCE(label, name)) = lower(?)"
    )
    params: list[object] = [parent_id, label]
    if exclude_id is not None:
        sql += " AND id <> ?"
        params.append(exclude_id)
    return db.execute(sql, params).fetchone() is not None


def _assert_parent_not_in_subtree(db, location_id: int,
                                  parent_id: int | None) -> None:
    if parent_id is None:
        return
    if parent_id == location_id:
        raise InvalidLocationParent(i18n.gettext("A location cannot be its own parent"))

    in_subtree = db.execute(
        "WITH RECURSIVE subtree(id) AS ("
        "  SELECT id FROM locations_live WHERE id = ? "
        "  UNION ALL "
        "  SELECT l.id FROM locations_live l JOIN subtree s ON l.parent_id = s.id"
        ") SELECT 1 FROM subtree WHERE id = ?",
        (location_id, parent_id),
    ).fetchone()
    if in_subtree:
        raise InvalidLocationParent(i18n.gettext("A location cannot be moved inside itself"))


def create_location(db, label: str, *, parent_id: int | None = None,
                    sort_order: int = 0) -> int:
    """Create one location node and return its id."""
    label = label.strip()
    if not label:
        raise LocationError(i18n.gettext("Location name cannot be blank"))

    parent = _parent(db, parent_id)
    if _duplicate_exists(db, label, parent_id):
        raise DuplicateLocation(i18n.gettext("A location with that name already exists here"))

    try:
        cursor = db.execute(
            "INSERT INTO locations (name, label, parent_id, sort_order, household_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (_full_name(parent, label), label, parent_id, sort_order,
             household.scope_id(db)),
        )
    except sqlite3.IntegrityError as exc:
        raise DuplicateLocation(i18n.gettext("A location with that name already exists here")) from exc
    return cursor.lastrowid


def find_by_path(db, name: str) -> int | None:
    """Return the id of the location whose full path equals `name`, or None.

    `locations.name` holds the whole tree path ("Office / Shelf 2"), so the
    match is on that full path, case-insensitively, after stripping `name`.
    """
    row = db.execute(
        "SELECT id FROM locations_live WHERE name = ? COLLATE NOCASE",
        (name.strip(),),
    ).fetchone()
    return row["id"] if row else None


def resolve_or_create(db, name: str) -> tuple[int, bool]:
    """Match `name` to an existing full path, else create a top-level node.

    Returns `(id, created)`. A blank name raises `LocationError`. A miss
    whose name contains " / " raises `LocationError` and writes nothing: the
    cell is never split into a chain of parents, because a foreign export's
    free text is not known to be a path. Callers cache per request.
    """
    name = name.strip()
    if not name:
        raise LocationError(i18n.gettext("Location name cannot be blank"))
    found = find_by_path(db, name)
    if found is not None:
        return found, False
    if " / " in name:
        raise LocationError(i18n.gettext('location "%(name)s" not found') % {"name": name})
    return create_location(db, name), True


def _rewrite_descendant_paths(db, parent_id: int) -> None:
    """Rebuild denormalised names below a renamed or moved node."""
    parent = _row(db, parent_id)
    children = db.execute(
        "SELECT id, name, label, parent_id, sort_order FROM locations_live "
        "WHERE parent_id = ? ORDER BY sort_order, lower(COALESCE(label, name)), id",
        (parent_id,),
    ).fetchall()
    for child in children:
        label = _node_label(child)
        db.execute(
            "UPDATE locations SET name = ?, label = ? WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (_full_name(parent, label), label, child["id"]),
        )
        _rewrite_descendant_paths(db, child["id"])


def update_location(db, location_id: int, label: str, *,
                    parent_id: int | None = None, sort_order: int = 0) -> None:
    """Rename/reparent one node and update every descendant's full path."""
    label = label.strip()
    if not label:
        raise LocationError(i18n.gettext("Location name cannot be blank"))

    _row(db, location_id)
    parent = _parent(db, parent_id)
    _assert_parent_not_in_subtree(db, location_id, parent_id)
    if _duplicate_exists(db, label, parent_id, exclude_id=location_id):
        raise DuplicateLocation(i18n.gettext("A location with that name already exists here"))

    try:
        db.execute(
            "UPDATE locations SET name = ?, label = ?, parent_id = ?, sort_order = ? "
            "WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
            (_full_name(parent, label), label, parent_id, sort_order, location_id),
        )
        _rewrite_descendant_paths(db, location_id)
    except sqlite3.IntegrityError as exc:
        raise DuplicateLocation(i18n.gettext("A location with that name already exists here")) from exc


def delete_location(db, location_id: int) -> None:
    """Delete a leaf location; parents must be emptied/moved deliberately."""
    _row(db, location_id)
    if db.execute(
        "SELECT 1 FROM locations_live WHERE parent_id = ? LIMIT 1", (location_id,)
    ).fetchone():
        raise LocationHasChildren(i18n.gettext("Move or remove child locations first"))

    # Preserve the single item-write funnel while clearing the legacy
    # compatibility projection. This also clears the primary copy through
    # item_write's #97 compatibility hook. Secondary copies are then cleared
    # by item_copies.location_id's ON DELETE SET NULL foreign key below.
    item_ids = [
        row["id"] for row in db.execute(
            "SELECT id FROM items_live WHERE location_id = ?", (location_id,)
        ).fetchall()
    ]
    if item_ids:
        from app.services.item_write import update_items_fields
        update_items_fields(db, item_ids, {"location_id": None})

    db.execute(
        "DELETE FROM locations WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (location_id,),
    )


def ancestors(db, location_id: int | None) -> tuple[list[dict], bool]:
    """(nodes from the top down to the location itself, whether that is all).

    Never repairs the tree. The second value is False when the walk met a
    cycle, a missing parent or `MAX_ANCESTORS`; the nodes are then the ones
    nearest the location. An id that names no live location gives no nodes.
    """
    nodes: list[dict] = []
    seen: set[int] = set()
    complete = True
    while location_id is not None:
        if location_id in seen or len(nodes) >= MAX_ANCESTORS:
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
        nodes.append(dict(node))
        location_id = node["parent_id"]
    return nodes[::-1], complete


def children(db, location_id: int) -> list[dict]:
    """The places directly inside one location, in their set order.

    Read by `parent_id`, so it also answers for a place in a parent cycle,
    which `location_tree` never reaches. A place that is its own parent does
    not list itself.
    """
    rows = db.execute(
        "SELECT id, name, label, parent_id, sort_order FROM locations_live "
        "WHERE parent_id = ? AND id <> ?",
        (location_id, location_id),
    ).fetchall()
    return [{**dict(row), "label": _node_label(row)} for row in sorted(rows, key=_sibling_key)]


def subtree(db, location_id: int) -> list[dict]:
    """The location, then every place below it: each parent before its children,
    and children in their set order. An id that names no live location gives [].

    Walks with its own stack and a visited set, so a deep chain cannot reach
    Python's recursion limit and a parent cycle ends, each place listed once.
    """
    rows = {row["id"]: row for row in db.execute(
        "SELECT id, name, label, parent_id, sort_order FROM locations_live"
    ).fetchall()}
    if location_id not in rows:
        return []
    by_parent: dict[int | None, list] = {}
    for row in rows.values():
        by_parent.setdefault(row["parent_id"], []).append(row)
    out: list[dict] = []
    seen: set[int] = set()
    stack = [rows[location_id]]
    while stack:
        row = stack.pop()
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        out.append({**dict(row), "label": _node_label(row)})
        stack.extend(sorted(by_parent.get(row["id"], []), key=_sibling_key, reverse=True))
    return out


def seed_location(locations, value: str) -> str:
    """The `?location=` text of a page address when it is the id of one of
    `locations`, else "". Compared as text, so any value gives a page."""
    return value if any(str(row["id"]) == value for row in locations) else ""


def location_tree(db):
    """Return all nodes in stable depth-first order with a computed depth."""
    rows = db.execute(
        "SELECT id, name, label, parent_id, sort_order FROM locations_live"
    ).fetchall()
    by_parent: dict[int | None, list] = {}
    for row in rows:
        by_parent.setdefault(row["parent_id"], []).append(row)
    for children in by_parent.values():
        children.sort(key=_sibling_key)

    out: list[dict] = []

    def visit(parent_id: int | None, depth: int, path: tuple[int, ...]) -> None:
        for row in by_parent.get(parent_id, []):
            out.append({
                "id": row["id"],
                "name": row["name"],
                "label": _node_label(row),
                "parent_id": row["parent_id"],
                "sort_order": row["sort_order"],
                "depth": depth,
                "ancestor_ids": list(path),
            })
            visit(row["id"], depth + 1, path + (row["id"],))

    visit(None, 0, ())
    return out