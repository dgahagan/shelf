"""The two player limits of a board game, judged as a pair.

A write that fills only one of them can leave "5 to 4 players". Three writes fill
the limits without a person looking at both: Update from BGG, a merge, and an
archive import that updates. Each leaves out a limit that would put the minimum
above the maximum, so the item's own values stay.
"""

LIMITS = ("min_players", "max_players")


def inverted(low, high) -> bool:
    """Whether the minimum is above the maximum. Text and None are never judged."""
    return all(isinstance(v, (int, float)) for v in (low, high)) and low > high


def drop_inverted(row, fields: dict) -> None:
    """Remove both limits from `fields` when writing them would leave the stored
    `row` with an inverted pair. An incoming pair that is itself inverted is dropped
    whole; one that is in order passes whole, whatever the row holds."""
    if any(k in fields for k in LIMITS) and inverted(*(fields.get(k, row[k]) for k in LIMITS)):
        for key in LIMITS:
            fields.pop(key, None)


def drop_inverted_update(db, item_id: int, updates: dict) -> None:
    """`drop_inverted` for the values of an archive record."""
    if any(key in updates for key in LIMITS):
        drop_inverted(db.execute("SELECT min_players, max_players FROM items_live WHERE id = ?",
                                 (item_id,)).fetchone(), updates)
