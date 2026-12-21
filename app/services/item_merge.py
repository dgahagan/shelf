"""Re-point a merged row's child records before the row is deleted (#86).

``items`` has five child tables declared ``ON DELETE CASCADE``. Deleting the
merged row therefore destroys its loan history, tags, cross-format links and
physical copies unless each one is re-pointed at the kept row first. Only
``scan_log`` and the reading history ever were, so a merge looked like it worked
and silently took the rest with it.

``item_copies`` became a casualty after the issue was written: first-class
physical copies shipped in 0.36.0, and that table carries acquisition price,
provenance, condition and copy barcode — the least reconstructible data in
Shelf.

Re-pointing is not a plain UPDATE for most of them. Each child table has its
own conflict rule, and getting one wrong raises ``IntegrityError`` mid-merge:

- ``item_tags`` is keyed on (item_id, tag_id), so a tag both rows carry
  collides.
- ``item_links`` is unique on (item_a_id, item_b_id), needs both columns
  re-pointed, and collapses into a self-link when the two rows were linked to
  each other.
- ``item_copies`` is unique on (item_id, copy_number) and has a partial unique
  index allowing one primary copy per item, so copies must be renumbered and
  at most one primary may survive.
- ``checkouts`` has no uniqueness constraint and is the only plain UPDATE.
- ``borrow_requests`` allows one pending request per (item, requester), so a
  requester pending on both rows collides; the two collapse into one.
- ``list_items`` is keyed on (list_id, item_id), so a list both rows are on
  collides — and it carries one rule the others do not, because ownership
  and wanting are mutually exclusive. ``app.services.lists.reparent`` holds
  both; the move lives there because that module is the one write path for
  the table.
"""

from app import household
from app.services import borrow_requests, fill_sessions, gifts, item_copies, lists, reading, up_next

# The fields a merge fills on the kept row from the merged-away one when the
# kept row has none. The merge route applies it; the Duplicates page reads it too.
MERGE_FILLABLE = frozenset(["subtitle", "authors", "publisher", "publish_year", "page_count",
                            "description", "series_name", "narrator", "isbn", "asin",
                            "disc_format"])

# Fields that move together or not at all. A note under another release's
# state would be wrong, so they are filled only when the kept row has neither.
MERGE_PAIR = ("digitization", "digitization_note")


def merge_fill(primary, other) -> dict:
    """The values a merge writes onto the kept row from one merged-away row.

    Each `MERGE_FILLABLE` field the kept row lacks and the other row has. And
    one rule that is not a fill: a `private` merged-away row makes the kept row
    `private` (row 14d, R8). The merge moves the other row's loans, tags,
    copies and filled fields onto the kept row, so keeping the kept row's
    `household` would show a library's viewers what an owner or member had
    hidden. The rule only ever tightens: a visible merged-away row never makes
    a private kept row visible.
    """
    fill = {f: other[f] for f in MERGE_FILLABLE if not primary[f] and other[f]}
    if not any(primary[f] for f in MERGE_PAIR) and any(other[f] for f in MERGE_PAIR):
        fill.update({f: other[f] for f in MERGE_PAIR})
    if other["visibility"] == "private" and primary["visibility"] != "private":
        fill["visibility"] = "private"
    return fill


def active_loan_ids(db, item_ids) -> set[int]:
    """Which of these items are currently checked out.

    Merging two rows that are both on loan would leave the kept row with two
    open checkouts, which no surface in Shelf can represent — ``pages.py``
    resolves ``lent_to`` with a ``LIMIT 1`` subquery, so the second loan would
    exist in the database and nowhere in the UI.
    """
    ids = list(item_ids)
    if not ids:
        return set()
    marks = ",".join("?" for _ in ids)
    rows = db.execute(
        f"SELECT DISTINCT item_id FROM checkouts_live "
        f"WHERE checked_in IS NULL AND item_id IN ({marks})",
        ids,
    ).fetchall()
    return {row["item_id"] for row in rows}


def _reparent_tags(db, keep_id: int, other_id: int) -> None:
    # OR IGNORE skips a tag the kept row already carries; the leftover row
    # stays on other_id and is cleared explicitly rather than left to the
    # cascade, so this function's effect does not depend on the DELETE.
    db.execute(
        "UPDATE OR IGNORE item_tags SET item_id = ? WHERE item_id = ?",
        (keep_id, other_id),
    )
    db.execute("DELETE FROM item_tags WHERE item_id = ?", (other_id,))


def _reparent_requests(db, keep_id: int, other_id: int) -> None:
    # Borrow requests follow the item, decided ones included: an approved
    # request names the loan the line above just moved. One requester may
    # hold one pending request per item (the partial key), so a requester
    # pending on both records keeps the kept record's: OR IGNORE skips the
    # move, and the leftover is cleared explicitly, the `_reparent_tags` way.
    # Two pending asks by one person for two records of one book are one ask.
    db.execute(
        "UPDATE OR IGNORE borrow_requests SET item_id = ? WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (keep_id, other_id),
    )
    db.execute(
        "DELETE FROM borrow_requests WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (other_id,),
    )
    # A kept row that is already private hides what just moved onto it, so
    # those pending asks are answered now. A kept row the merge *makes*
    # private is answered by the update funnel when `merge_fill`'s
    # visibility is written; this call is a no-op for a visible kept row.
    borrow_requests.decline_pending_for_items(db, [keep_id])


def _reparent_state(db, keep_id: int, other_id: int) -> None:
    # Per-user personal state (Households 2b, D9), folded per column. For a
    # user holding a row on both items, every personal column the kept row has
    # NULL takes the other row's value, so a kept row holding only a rating
    # still receives the other item's status and dates, and the reverse. The
    # kept row wins a conflict; nothing non-NULL on either side is lost. A user
    # with a row on the other item only has it moved, the `_reparent_tags` way.
    # The column list comes from `household.PERSONAL_ITEM_COLUMNS`, so a new
    # personal column is folded without editing this function. Plain per-row
    # SQL with no scope read, because `_retire_kids_book` runs this at boot
    # with no user.
    fill = ", ".join(
        f"{c} = COALESCE({c}, (SELECT o.{c} FROM user_item_state o "
        f"WHERE o.item_id = :other AND o.user_id = user_item_state.user_id))"
        for c in household.PERSONAL_ITEM_COLUMNS
    )
    both = (
        "item_id = :keep AND EXISTS (SELECT 1 FROM user_item_state o "
        "WHERE o.item_id = :other AND o.user_id = user_item_state.user_id)"
    )
    db.execute(f"UPDATE user_item_state SET {fill} WHERE {both}",
               {"keep": keep_id, "other": other_id})
    # The column fold can pair a `reading`/`paused` status with a finish date
    # taken from the other row. An open read has no finish date, so clear it
    # (a physical UPDATE, as the fold above is: this function has no scope).
    db.execute(
        "UPDATE user_item_state SET date_finished = NULL "
        f"WHERE {both} AND reading_status IN ('reading', 'paused') "
        "AND date_finished IS NOT NULL",
        {"keep": keep_id, "other": other_id},
    )
    db.execute(
        "UPDATE OR IGNORE user_item_state SET item_id = ? WHERE item_id = ?",
        (keep_id, other_id),
    )
    db.execute("DELETE FROM user_item_state WHERE item_id = ?", (other_id,))


def _reparent_links(db, keep_id: int, other_id: int) -> None:
    # A link between the two rows describes a relationship that stops existing
    # the moment they are one row. Drop it first, in both directions, or the
    # re-point below turns it into a self-link.
    db.execute(
        "DELETE FROM item_links WHERE (item_a_id = ? AND item_b_id = ?) "
        "OR (item_a_id = ? AND item_b_id = ?)",
        (keep_id, other_id, other_id, keep_id),
    )
    db.execute(
        "UPDATE OR IGNORE item_links SET item_a_id = ? WHERE item_a_id = ?",
        (keep_id, other_id),
    )
    db.execute(
        "UPDATE OR IGNORE item_links SET item_b_id = ? WHERE item_b_id = ?",
        (keep_id, other_id),
    )
    db.execute(
        "DELETE FROM item_links WHERE item_a_id = ? OR item_b_id = ?",
        (other_id, other_id),
    )


def _reparent_copies(db, keep_id: int, other_id: int) -> None:
    keep_has_primary = db.execute(
        "SELECT 1 FROM copies_live WHERE item_id = ? AND is_primary = 1", (keep_id,)
    ).fetchone() is not None
    highest = db.execute(
        "SELECT COALESCE(MAX(copy_number), 0) AS n FROM item_copies WHERE item_id = ?",
        (keep_id,),
    ).fetchone()["n"]
    # Physical, deliberately, and NOT the predict-a-UNIQUE-violation class
    # most of this module's exemptions are: reading copies_live here would
    # make a trashed copy of the losing item invisible, so it would stay
    # parented to `other_id` and be destroyed by the caller's cascading
    # DELETE two lines later — a restorable row lost for good. A copy that has
    # left is hidden the same way, and its date, reason and note are the
    # history kept for it. `deleted_at`, the three `left_*` columns and
    # `is_primary` are carried through untouched below; this read only
    # changes which rows are found, not what is done with them.
    rows = db.execute(
        "SELECT id FROM item_copies WHERE item_id = ? ORDER BY copy_number, id",
        (other_id,),
    ).fetchall()

    # Numbering continues above the kept row's highest, so no copy_number
    # collides and the kept row's own copies keep the numbers the user knows.
    # The merged row has at most one primary (its own partial unique index
    # guarantees that), so demoting every moved copy when the kept row already
    # has one leaves exactly one primary either way. A trashed copy always
    # carries is_primary = 0 by trash_copy's own demote contract (it demotes
    # in the same statement that stamps deleted_at), and a departed one by
    # depart_copy's, so moving one along with the rest can never mint a second
    # primary.
    for offset, row in enumerate(rows, start=1):
        fields = {"item_id": keep_id, "copy_number": highest + offset}
        if keep_has_primary:
            fields["is_primary"] = 0
        item_copies.update_copy(db, row["id"], fields)


def reparent_children(db, keep_id: int, other_id: int) -> None:
    """Move every child record of ``other_id`` onto ``keep_id``.

    Must run before the caller deletes the ``other_id`` row. Safe to call
    when the merged row has no children.

    **What is deliberately not moved, and why.** ``romm_records``,
    ``komga_records``, ``periodical_issues`` and the ``music_*`` tables each
    key a single item by design — a row there describes *this* item's
    external record or its track list, not a fact about the work that should
    survive onto another row. They are left to the cascade. So is
    ``item_authors``: it is an index derived from each row's own ``authors``
    string, and the kept row's fill re-derives it through ``item_write``.
    ``price_history`` is left to the cascade as well: prices are re-fetched
    for the kept record's identifier, and the merged-away record's series
    belongs to another barcode. ``duplicate_dismissals`` is left to the
    cascade too: a dismissal names a pair of records, and the merged-away
    record's rows go with it (ON DELETE CASCADE).
    Everything whose loss the user would notice, and could not reconstruct, is
    moved here. That includes ``audit_entries``: an audit report keeps the
    merged-away record's *found* and *moved here* rows. So does a Shelf Fill
    session's ``fill_entries`` (``fill_sessions.reparent``): what was filed
    stays in the session. It also includes a
    trashed copy, which is restorable, and a copy that has left, whose row is
    its only history, so losing either is exactly what this rule forbids; ``_reparent_copies`` selects from the physical table for
    that reason.

    ``user_item_state`` is moved too, per user (``_reparent_state``): each
    reader's reading state follows the kept row, and every user's
    ``user_reads`` rows move with it (``reading.reparent``). So does each
    reader's place in their Up Next queue (``up_next.reparent``).

    ``borrow_requests`` are moved, pending and decided alike
    (``_reparent_requests``). A pending request is a person waiting on an
    answer; losing it to the cascade would leave them waiting with nobody
    told. A requester pending on both records keeps one request.
    """
    db.execute(
        "UPDATE scan_log SET item_id = ? WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (keep_id, other_id),
    )
    db.execute("UPDATE audit_entries SET item_id = ? WHERE item_id = ?", (keep_id, other_id))
    fill_sessions.reparent(db, keep_id, other_id)
    db.execute("UPDATE checkouts SET item_id = ? WHERE item_id = ?", (keep_id, other_id))
    _reparent_requests(db, keep_id, other_id)
    _reparent_tags(db, keep_id, other_id)
    _reparent_state(db, keep_id, other_id)
    # After the state fold: the reads are fitted to the folded summary (G208).
    reading.reparent(db, keep_id, other_id)
    # reading_entries cascade from user_reads, not from items, so they need no
    # line here: they move with the reads reading.reparent moves, and where it
    # deletes the other item's open read it first moves that read's entries
    # onto the keeper's open read (G208).
    # Also after the state fold: an item now being read leaves the queue.
    up_next.reparent(db, keep_id, other_id)
    _reparent_links(db, keep_id, other_id)
    _reparent_copies(db, keep_id, other_id)
    lists.reparent(db, keep_id, other_id)
    gifts.reparent(db, keep_id, other_id)
