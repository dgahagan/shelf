"""The two player limits of a board game, judged as a pair.

A write that fills only one of them can leave "5 to 4 players". Three writes fill
the limits without a person looking at both: Update from BGG, a merge, and an
archive import that updates. Each leaves out a limit that would put the minimum
above the maximum, so the item's own values stay.
"""

import re

LIMITS = ("min_players", "max_players")

# The text an INTEGER column turns into a number. ASCII digits only, as in SQLite.
_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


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


def _as_stored(value):
    """An archive's value as the column will hold it: the text "4" becomes 4."""
    return float(value) if isinstance(value, str) and _NUMBER.fullmatch(value) else value


def drop_inverted_update(db, item_id: int, updates: dict) -> None:
    """`drop_inverted` for the values of an archive record, which may be text. What
    is kept is written as the archive has it."""
    judged = {k: _as_stored(updates[k]) for k in LIMITS if k in updates}
    if not judged:
        return
    row = db.execute("SELECT min_players, max_players FROM items_live WHERE id = ?",
                     (item_id,)).fetchone()
    drop_inverted(row, judged)
    if not judged:
        for key in LIMITS:
            updates.pop(key, None)
