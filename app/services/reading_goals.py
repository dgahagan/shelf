"""The signed-in reader's yearly reading goal, one per library.

A goal is a `user_settings` row: key `reading_goal.<household id>.<year>`,
value the number. This module is the only code that builds that key or parses
the value, and a value that does not parse reads as no goal.

The progress is `finishes.books_in_year`, so the goal and the year's bar in
"Books Read per Year" show the same number.

Every function takes the caller's open connection, whose scope names the
reader and the library. Nothing here logs, so a caller may hold a write
transaction (G3).
"""
from __future__ import annotations

import re

from app import household
from app.services import finishes, shared_reads, user_settings

MIN_GOAL = 1
MAX_GOAL = 9999

# ASCII digits only, and at most four, so `int()` never sees a long string.
_NUMBER = re.compile(r"[0-9]{1,4}")


def parse(raw: str) -> int | None:
    """`raw` as a goal from `MIN_GOAL` to `MAX_GOAL`, or None."""
    text = raw.strip()
    if not _NUMBER.fullmatch(text):
        return None
    goal = int(text)
    return goal if MIN_GOAL <= goal <= MAX_GOAL else None


def _key(db, year: int) -> str:
    return f"reading_goal.{household.scope_id(db)}.{year}"


def save(db, year: int, goal: int) -> None:
    """Store `goal` as the reader's goal for `year`."""
    user_settings.put(db, household.scope_user(db), _key(db, year), str(goal))


def clear(db, year: int) -> None:
    """Delete the reader's goal for `year`."""
    user_settings.clear(db, household.scope_user(db), _key(db, year))


def card(db, year: int) -> dict:
    """What a goal card shows for `year`.

    `goal` is None when none is set. `count` is never capped; `percent` is
    rounded down and stops at 100. `household_id` is the library the card was
    drawn for, which its forms send back. `count_shared` is whether shared
    reads count for the reader, or None when they have none to choose about.
    """
    goal = parse(user_settings.get(db, household.scope_user(db), _key(db, year)))
    count = finishes.books_in_year(db, year)
    return {
        "household_id": household.scope_id(db),
        "year": year,
        "goal": goal,
        "count": count,
        "percent": min(100, count * 100 // goal) if goal else 0,
        "reached": goal is not None and count >= goal,
        "count_shared": shared_reads.counts(db) if shared_reads.any_shared(db) else None,
    }
