"""Read-only Browse captions over the existing author index.

Keep this presentation reader separate from author_index, whose import boundary
protects the index's write funnel. No router needs writer access to render cards.
"""

from app.services import authors as authors_svc


def for_items(db, items) -> dict[int, dict]:
    """One visible credit per item, resolved in one page-sized read.

    Use the item's spelling, not whichever spelling first created the author.
    An absent or stale index is plain text, never a guessed link. This is HTML
    presentation data, deliberately not part of the shared catalogue/API DTO.
    """
    items = list(items)
    if not items:
        return {}
    marks = ",".join("?" for _ in items)
    indexed = {
        row["item_id"]: row
        for row in db.execute(
            "SELECT ia.item_id, ia.author_id, a.name_key, ia.role "
            "FROM item_authors ia JOIN authors_live a ON a.id = ia.author_id "
            "JOIN items_live i ON i.id = ia.item_id "
            f"WHERE ia.position = 0 AND ia.item_id IN ({marks})",
            [item["id"] for item in items],
        )
    }
    credits = {}
    for item in items:
        parsed = authors_svc.parse(item["authors"])
        row = indexed.get(item["id"])
        if not parsed or row is None:
            continue
        first = parsed[0]
        if (first.name_key, first.role) != (row["name_key"], row["role"]):
            continue
        credits[item["id"]] = {
            "id": row["author_id"], "name": first.name, "role": first.role,
            "more": len(parsed) > 1,
        }
    return credits
