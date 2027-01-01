"""The editions and adaptations an item's page lists, as plain data.

An edition is another item reached over ``format`` links alone, through as many
steps as needed (``media_groups.edition_ids``). An adaptation is a different
work, so it is listed apart and only when linked directly.

Everything runs on the caller's connection, inside the caller's read
transaction (G228): one query per kind of fact, never one per row. The rows
carry no markup and no translated text; the template owns the words.
"""

from app import features
from app.config import MEDIA_TYPES, MUSIC_MEDIA_TYPES
from app.database import get_setting
from app.services import kavita_sync, komga_sync, lists, media_groups, romm_sync
from app.services.audiobookshelf import get_playback_url
from app.services.browse_query import LOCATION_NAMES_SQL

_TYPE_ORDER = {media_type: n for n, media_type in enumerate(MEDIA_TYPES)}


def block(db, item_id: int) -> dict:
    """``{"editions": [...], "adaptations": [...]}`` for one item.

    ``editions`` includes the item itself, and is empty when it has no other
    edition. Both are empty for an item this connection may not see.
    """
    return {"editions": _editions(db, item_id), "adaptations": _adaptations(db, item_id)}


def places_swap(db, item_id: int) -> dict:
    """What a copies reply needs to refresh the item's places in its own row.

    Empty for an item without another edition: its page has no such target.
    """
    if not media_groups.edition_ids(db, item_id):
        return {}
    row = db.execute(
        f"SELECT {LOCATION_NAMES_SQL} AS places FROM items_live i WHERE i.id = ?", (item_id,)
    ).fetchone()
    return {"edition_places_oob": True, "places": row["places"]}


def _editions(db, item_id: int) -> list[dict]:
    ids = media_groups.edition_ids(db, item_id, include_self=True)
    if len(ids) < 2:
        return []
    marks = ",".join("?" * len(ids))
    rows = db.execute(
        "SELECT i.id, i.title, i.media_type, i.publisher, i.publish_year, i.owned, i.abs_id, "
        "mr.label, mr.catalog_number, "
        f"{LOCATION_NAMES_SQL} AS location_names, "
        "(SELECT b.name FROM checkouts_live c JOIN borrowers_live b ON c.borrower_id = b.id "
        " WHERE c.item_id = i.id AND c.checked_in IS NULL LIMIT 1) AS lent_to, "
        f"{lists.WISHLISTED_SQL} AS wishlisted "
        "FROM items_live i LEFT JOIN music_releases mr ON mr.item_id = i.id "
        f"WHERE i.id IN ({marks})",
        ids,
    ).fetchall()
    current_title = next(_fold(row["title"]) for row in rows if row["id"] == item_id)
    lending = features.feature_enabled("lending")
    music = features.feature_enabled("music")
    links = _access_links(db, rows)
    return [
        {
            "id": row["id"],
            "media_type": row["media_type"],
            "current": row["id"] == item_id,
            "title": None if _fold(row["title"]) == current_title else row["title"],
            "details": _details(row, music),
            "owned": bool(row["owned"]),
            "wishlisted": bool(row["wishlisted"]),
            "locations": row["location_names"],
            "lent_to": row["lent_to"] if lending else None,
            "links": links[row["id"]],
        }
        for row in sorted(rows, key=lambda row: _sort_key(row, item_id))
    ]


def _fold(text) -> str:
    return str(text or "").strip().casefold()


def _sort_key(row, item_id: int) -> tuple:
    # The column can hold text, which does not compare with a number.
    year = row["publish_year"] if isinstance(row["publish_year"], int) else None
    return (
        row["id"] != item_id,
        not row["owned"],
        _TYPE_ORDER.get(row["media_type"], len(_TYPE_ORDER)),
        year is None,
        year or 0,
        row["id"],
    )


def _details(row, music: bool) -> list[str]:
    """Publisher, label, catalogue number and year, whichever are known."""
    values = [row["publisher"]]
    if music and row["media_type"] in MUSIC_MEDIA_TYPES:
        # A MusicBrainz import stores the label as the publisher too.
        if _fold(row["label"]) != _fold(row["publisher"]):
            values.append(row["label"])
        values.append(row["catalog_number"])
    values.append(row["publish_year"])
    texts = (str(value or "").strip() for value in values)
    return [text for text in texts if text]


def _access_links(db, rows) -> dict[int, list[dict]]:
    """Each row's links to open it in its own app, from stored values only."""
    ids = [row["id"] for row in rows]
    by_service: list[tuple[str, dict[int, str]]] = []
    if features.feature_enabled("abs_sync"):
        abs_url = get_setting(db, "abs_url")
        public_url = get_setting(db, "abs_public_url")
        if abs_url:
            by_service.append(("audiobookshelf", {
                row["id"]: get_playback_url(abs_url, row["abs_id"], public_url)
                for row in rows if row["abs_id"]
            }))
    if features.feature_enabled("komga"):
        by_service.append(("komga", komga_sync.item_urls(db, ids)))
    if features.feature_enabled("kavita"):
        by_service.append(("kavita", kavita_sync.item_urls(db, ids)))
    if features.feature_enabled("romm"):
        by_service.append(("romm", romm_sync.item_urls(db, ids)))
    return {
        item_id: [{"service": service, "url": urls[item_id]}
                  for service, urls in by_service if item_id in urls]
        for item_id in ids
    }


def _adaptations(db, item_id: int) -> list[dict]:
    # DISTINCT: a merge can leave the same link stored in both directions.
    rows = db.execute(
        "SELECT DISTINCT i.id, i.title, i.media_type, i.publish_year "
        "FROM item_links il "
        "JOIN items_live me ON me.id = ? AND me.id IN (il.item_a_id, il.item_b_id) "
        "JOIN items_live i ON i.id = CASE WHEN il.item_a_id = me.id "
        "THEN il.item_b_id ELSE il.item_a_id END "
        "WHERE il.link_type = 'adaptation'",
        (item_id,),
    ).fetchall()
    return [dict(row) for row in sorted(rows, key=lambda row: (_fold(row["title"]), row["id"]))]
