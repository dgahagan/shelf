"""SQL for "today" and for the day of a stored moment, by the server's clock.

A stored moment is UTC text. A day a person chose or sees (a due date, the day
an item was added) is a day in the server's own time zone, the one `TZ` sets
and the one Python's `date.today()` gives. `date('now')` in SQL is the UTC day
and can be a day off, so no query decides anything by it.
"""

#: SQL: today's date, the same day as `date.today()`.
TODAY = "date('now', 'localtime')"

_FULL_MOMENT = ("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
                "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]")


def local_stamp(column: str) -> str:
    """SQL: `column`, a stored UTC moment, as local time.

    Only a full `YYYY-MM-DD HH:MM:SS` is moved. An imported archive can hold a
    date alone or plain text: SQLite would move the first to the day before
    and turn the second into NULL, so both stay as they are.
    """
    return (f"(CASE WHEN {column} GLOB '{_FULL_MOMENT}' "
            f"THEN COALESCE(datetime({column}, 'localtime'), {column}) ELSE {column} END)")
