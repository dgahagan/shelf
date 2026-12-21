"""The values a departure may hold: the reasons, and the parsers that judge them.

Apart from ``copy_departures`` because the archive reader needs them too. That
module writes to the database, and the reader, the trust boundary for an
untrusted file, must not be able to reach one
(``tests/test_archive_modules.py``). Keep this module free of any import that
does.
"""

import re
from datetime import date
from typing import Any

from app import i18n
from app.i18n import N_

#: Why a copy left, in form order. The labels are translated where they are
#: rendered (G154).
REASONS: dict[str, str] = {
    "donated": N_("Donated"),
    "sold": N_("Sold"),
    "gifted": N_("Given as a gift"),
    "replaced": N_("Replaced"),
    "lost": N_("Lost"),
}

NOTE_MAX = 500

# `date.fromisoformat` alone also takes `20261220` and `2026-W51-7`.
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class DepartureRefused(ValueError):
    """A departure that may not be recorded; the message is user-facing.

    `code` says which rule refused it: `reason`, `date`, `date_future`,
    `note`, `on_loan` and `ownership` are answers the person can correct on
    the form; `has_copy` and `no_copy` mean the form itself no longer applies.
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def parse_reason(value: Any) -> str:
    """One of `REASONS`, or `DepartureRefused`."""
    if not isinstance(value, str) or value not in REASONS:
        raise DepartureRefused("reason", i18n.gettext("Choose why it left."))
    return value


def parse_date(value: Any, *, today: date | None = None) -> str:
    """A real day written `YYYY-MM-DD`, or `DepartureRefused`.

    A later day than `today` is refused. Without `today` there is no such
    check: an archive may come from a server whose day is ahead of this one's.
    """
    try:
        if not isinstance(value, str) or not _DAY.fullmatch(value):
            raise ValueError("not a YYYY-MM-DD string")
        day = date.fromisoformat(value)
    except ValueError:
        raise DepartureRefused("date", i18n.gettext("Enter a valid date.")) from None
    if today is not None and day > today:
        raise DepartureRefused(
            "date_future", i18n.gettext("The date cannot be in the future."))
    return value


def parse_note(value: Any) -> str | None:
    """The note as stored, `None` when blank, or `DepartureRefused`.

    A browser sends each line break as `\\r\\n`, so the limit is applied after
    that is read as one character: the person counts what they typed.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise DepartureRefused("note", i18n.gettext("Enter the note as text."))
    note = value.replace("\r\n", "\n").strip()
    if len(note) > NOTE_MAX:
        raise DepartureRefused(
            "note",
            i18n.gettext("The note is too long (%(max)s characters at most).")
            % {"max": NOTE_MAX},
        )
    return note or None
