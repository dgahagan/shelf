"""Related-media groups built from Shelf's existing ``item_links`` graph.

A group is the connected component of item links, not a second collection
record. That means A↔B and B↔C naturally presents A/B/C as one related-media
group without duplicating membership state.

This foundation is intentionally manual-first. Automatic matching by title,
ISBN or provider identity can be layered on later with stronger evidence;
cross-media relationships such as a novel and its film adaptation should
never be guessed from a title alone.
"""

from __future__ import annotations

from app import i18n


LINK_TYPES = frozenset({"format", "related", "adaptation"})


def link_items(
    db,
    item_a_id: int,
    item_b_id: int,
    *,
    link_type: str = "related",
) -> bool:
    """Create one undirected item link, returning True only when newly added."""
    if item_a_id == item_b_id:
        return False
    if link_type not in LINK_TYPES:
        raise ValueError(i18n.gettext("Unknown related-media link type"))

    rows = db.execute(
        "SELECT id FROM items_live WHERE id IN (?, ?)", (item_a_id, item_b_id)
    ).fetchall()
    if {row["id"] for row in rows} != {item_a_id, item_b_id}:
        return False

    a_id, b_id = sorted((item_a_id, item_b_id))
    cursor = db.execute(
        "INSERT OR IGNORE INTO item_links (item_a_id, item_b_id, link_type) "
        "VALUES (?, ?, ?)",
        (a_id, b_id, link_type),
    )
    return bool(cursor.rowcount)


def unlink_items(db, item_a_id: int, item_b_id: int) -> bool:
    """Remove the direct edge between two items, regardless of orientation."""
    if item_a_id == item_b_id:
        return False
    # Both orders: an item merge can store a pair either way round, or both.
    # The outer parentheses keep the household checks on both halves.
    cursor = db.execute(
        "DELETE FROM item_links WHERE ((item_a_id = ? AND item_b_id = ?) "
        "OR (item_a_id = ? AND item_b_id = ?)) "
        # Both ends this household's (Households 1a), as duplicates.restore.
        "AND item_a_id IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope)) AND item_b_id IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope))",
        (item_a_id, item_b_id, item_b_id, item_a_id),
    )
    return bool(cursor.rowcount)


def _walk_ids(db, item_id: int, link_type: str | None, include_self: bool) -> list[int]:
    """The one traversal behind ``related_ids`` and ``edition_ids``.

    Check every edge before traversing it, not only the hydrated result: an
    unavailable intermediary must not connect two otherwise unrelated items.
    Links stay stored, so restoring an item restores its relationships too.
    ``link_type`` of None follows every edge type.
    """
    if not db.execute("SELECT 1 FROM items_live WHERE id = ?", (item_id,)).fetchone():
        return []

    rows = db.execute(
        """WITH RECURSIVE connected(id) AS (
               SELECT ?
               UNION
               SELECT CASE
                        WHEN il.item_a_id = connected.id THEN il.item_b_id
                        ELSE il.item_a_id
                      END
                FROM item_links il
                JOIN items_live a ON a.id = il.item_a_id
                JOIN items_live b ON b.id = il.item_b_id
                JOIN connected
                 ON il.item_a_id = connected.id OR il.item_b_id = connected.id
                WHERE (? IS NULL OR il.link_type = ?)
           )
           SELECT id FROM connected ORDER BY id""",
        (item_id, link_type, link_type),
    ).fetchall()
    ids = [row["id"] for row in rows]
    if not include_self:
        ids = [value for value in ids if value != item_id]
    return ids


def related_ids(db, item_id: int, *, include_self: bool = False) -> list[int]:
    """Return the live, visible item-link component containing ``item_id``."""
    return _walk_ids(db, item_id, None, include_self)


def edition_ids(db, item_id: int, *, include_self: bool = False) -> list[int]:
    """Like ``related_ids``, but following only ``format`` links."""
    return _walk_ids(db, item_id, "format", include_self)


def related_items(db, item_id: int, *, include_self: bool = False):
    """Hydrate a related-media component in stable display order."""
    ids = related_ids(db, item_id, include_self=include_self)
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    return db.execute(
        f"SELECT * FROM items_live WHERE id IN ({placeholders}) "
        "ORDER BY title COLLATE NOCASE, media_type, id",
        tuple(ids),
    ).fetchall()


def direct_links(db, item_id: int) -> list[dict]:
    """Return direct neighbours and edge types for edit/detail UIs."""
    rows = db.execute(
        """SELECT il.link_type,
                  CASE WHEN il.item_a_id = ? THEN il.item_b_id ELSE il.item_a_id END AS item_id,
                  i.title, i.media_type, i.cover_path
           FROM item_links il
           JOIN items_live i ON i.id = CASE
               WHEN il.item_a_id = ? THEN il.item_b_id ELSE il.item_a_id END
           WHERE il.item_a_id = ? OR il.item_b_id = ?
           ORDER BY i.title COLLATE NOCASE, i.media_type, i.id""",
        (item_id, item_id, item_id, item_id),
    ).fetchall()
    return [dict(row) for row in rows]


def search_candidates(db, item_id: int, query: str, *, limit: int = 20):
    """Prefer the same title by a shared creator within the usual search results."""
    current = db.execute(
        "SELECT trim(title), trim(coalesce(subtitle, '')) FROM items_live WHERE id = ?",
        (item_id,),
    ).fetchone()
    if not current:
        return []
    title, subtitle = current
    excluded = sorted(related_ids(db, item_id, include_self=True))
    q = (query or "").strip()
    if not q:
        return []
    like = f"%{q}%"
    placeholders = ",".join("?" for _ in excluded)
    # Rank before LIMIT. Only look up credits for the same title, where a
    # subtitle missing on either side agrees and two different ones do not, and
    # count a shared creator once even when several names overlap. A narrator
    # or translator in common isn't enough to move a result up the list.
    creator_roles = "('', 'artist', 'composer', 'illustrations', 'illustrator', 'performer')"
    return db.execute(
        f"""SELECT * FROM items_live i
            WHERE (title LIKE ? COLLATE NOCASE
               OR authors LIKE ? COLLATE NOCASE
               OR series_name LIKE ? COLLATE NOCASE)
              AND id NOT IN ({placeholders})
            ORDER BY CASE WHEN trim(title) = ? COLLATE NOCASE AND trim(title) <> ''
                           AND (trim(coalesce(subtitle, '')) = ? COLLATE NOCASE
                                OR trim(coalesce(subtitle, '')) = '' OR ? = '')
                     THEN EXISTS (
                         SELECT 1 FROM item_authors c
                         JOIN item_authors anchor ON anchor.author_id = c.author_id
                         JOIN authors_live a ON a.id = c.author_id
                         WHERE c.item_id = i.id AND anchor.item_id = ?
                           AND coalesce(c.role, '') IN {creator_roles}
                           AND coalesce(anchor.role, '') IN {creator_roles}
                           AND a.name_key NOT IN ('unknown', 'unknown artist', 'unknown author',
                                                  'anonymous', 'various', 'various artists')
                     ) ELSE 0 END DESC,
                     title COLLATE NOCASE, media_type, id
            LIMIT ?""",
        (like, like, like, *excluded, title, subtitle, subtitle, item_id, limit),
    ).fetchall()
