"""Read-only catalogue summary for Shelf's future Home page.

The dashboard deliberately knows nothing about which media types are physical
or digital. It reports facts already present in upstream Shelf — catalogue
size, ownership, lending, cover completeness, media-type counts and recent
additions — so future media families can appear automatically without this
service needing edits.
"""

from __future__ import annotations

from app.features import feature_enabled
from app.services import journal, lists, up_next as up_next_queue


def dashboard_summary(db, *, recent_limit: int = 8, strip_limit: int = 8) -> dict:
    """Return stable, presentation-neutral metrics for the Home page.

    `in_progress_items`, `up_next_items` and `want_to_items` are the scope
    user's own state: `up_next_items` is their Up Next queue in order, and
    `want_to_items` is their Want to read items newest-added first, leaving out
    the ones `up_next_items` shows (excluded in SQL, so the strip still fills).
    The three are empty at `strip_limit=0`. The views carry the scope user's
    own rows, so a caller must enter `household.user_scope(<uid>)` around its
    `get_db()` (G187). With no user in scope the three are empty.

    With the `journal` feature on, each in-progress row also carries
    `progress` (`journal.latest_progress`'s entry, or None) and
    `journal_units` (the units an entry on it may use).
    """
    total = db.execute("SELECT COUNT(*) AS c FROM items_live").fetchone()["c"]
    owned = db.execute(
        "SELECT COUNT(*) AS c FROM items_live WHERE owned = 1"
    ).fetchone()["c"]
    wishlist = db.execute(
        f"SELECT COUNT(*) AS c FROM items_live i WHERE {lists.WISHLISTED_SQL}"
    ).fetchone()["c"]
    lent_out = db.execute(
        "SELECT COUNT(DISTINCT c.item_id) AS c FROM checkouts_live c "
        "JOIN items_live i ON i.id = c.item_id WHERE c.checked_in IS NULL"
    ).fetchone()["c"]
    # Excludes items dismissed in the cover review queue, so this tile and
    # Settings' "N items without a cover" are the same number. Before the queue
    # existed they always agreed; letting them diverge would put two different
    # counts of the same apparent thing on two screens, with this tile not even
    # clickable to reconcile them (Dan's call, 2026-09-09).
    missing_cover = db.execute(
        "SELECT COUNT(*) AS c FROM items_live "
        "WHERE (cover_path IS NULL OR TRIM(cover_path) = '') "
        "AND cover_review_dismissed = 0"
    ).fetchone()["c"]

    type_rows = db.execute(
        "SELECT i.media_type, COUNT(*) AS item_count, "
        "SUM(CASE WHEN i.owned = 1 THEN 1 ELSE 0 END) AS owned_count, "
        f"SUM(CASE WHEN {lists.WISHLISTED_SQL} THEN 1 ELSE 0 END) AS wishlist_count "
        "FROM items_live i GROUP BY i.media_type "
        "ORDER BY item_count DESC, i.media_type COLLATE NOCASE"
    ).fetchall()
    media_types = [dict(row) for row in type_rows]

    limit = max(0, min(int(recent_limit), 50))
    recent = []
    if limit:
        recent = [
            dict(row)
            for row in db.execute(
                "SELECT i.id, i.title, i.authors, i.media_type, i.cover_path, i.owned, "
                f"i.created_at, {lists.WISHLISTED_SQL} AS wishlisted "
                "FROM items_live i ORDER BY i.created_at DESC, i.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        ]

    strip = max(0, min(int(strip_limit), 50))
    in_progress = []
    up_next = []
    want_to = []
    if strip:
        columns = (
            "SELECT i.id, i.title, i.authors, i.media_type, i.cover_path, i.owned, "
            f"i.created_at, {lists.WISHLISTED_SQL} AS wishlisted, i.reading_status, "
            "i.page_count, i.duration_mins "
            "FROM items_live i "
        )
        in_progress = [
            dict(row)
            for row in db.execute(
                columns + "WHERE i.reading_status = 'reading' "
                "ORDER BY i.date_started IS NULL, i.date_started DESC, i.id DESC LIMIT ?",
                (strip,),
            ).fetchall()
        ]
        if in_progress and feature_enabled("journal"):
            # The reading journal's progress line (T9): one query for the
            # strip, through the views on this connection, so it is the scope
            # user's own open read and nobody else's. `strip_limit=0` callers
            # (`/api/v1/stats`) never reach it.
            latest = journal.latest_progress(db, [row["id"] for row in in_progress])
            for row in in_progress:
                row["progress"] = latest.get(row["id"])
                row["journal_units"] = journal.offered_units(row)
        up_next = up_next_queue.listing(db, limit=strip)
        queued = [row["id"] for row in up_next]
        # `items_live` exposes only the personal columns of `user_item_state`,
        # not its `updated_at`, so "newest" here is when the item was added.
        marks = ",".join("?" for _ in queued)
        want_to = [
            dict(row)
            for row in db.execute(
                columns + "WHERE i.reading_status = 'want_to_read' "
                + (f"AND i.id NOT IN ({marks}) " if queued else "")
                + "ORDER BY i.created_at DESC, i.id DESC LIMIT ?",
                (*queued, strip),
            ).fetchall()
        ]

    return {
        "total_count": total,
        "owned_count": owned,
        "wishlist_count": wishlist,
        "lent_out_count": lent_out,
        "missing_cover_count": missing_cover,
        "media_types": media_types,
        "recent_items": recent,
        "in_progress_items": in_progress,
        "up_next_items": up_next,
        "want_to_items": want_to,
    }
