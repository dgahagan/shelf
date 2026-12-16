"""Keep a CSV cell from running as a spreadsheet formula.

`escape` is the export half and `unescape` the import half; they sit side by
side so they stay inverse. A text cell that starts with `=`, `+`, `-`, `@`, a
tab or a carriage return gets one `'` in front, which a spreadsheet shows as
plain text. Counting the leading quotes makes it reversible: the title `'=A`
goes out as `''=A` and comes back as `'=A`.

Only Shelf's own format is unescaped on import. A cell that is wholly a plain
number (`-1`) is left alone both ways.
"""

import re

_TRIGGER = re.compile(r"'*[=+\-@\t\r]")
_ESCAPED = re.compile(r"'+[=+\-@\t\r]")
# fullmatch, never `$`: `$` accepts a trailing newline.
_PLAIN_NUMBER = re.compile(r"-?[0-9]+(\.[0-9]+)?")


def escape(value):
    """Return `value` with one `'` in front if a spreadsheet could run it."""
    if not isinstance(value, str):
        return value
    if _TRIGGER.match(value) and not _PLAIN_NUMBER.fullmatch(value):
        return "'" + value
    return value


def unescape(value):
    """Undo `escape`: remove one leading `'` from an escaped cell."""
    if isinstance(value, str) and _ESCAPED.match(value):
        return value[1:]
    return value


def unescape_row(row: dict) -> dict:
    """A new dict with every text cell unescaped. A list (DictReader's
    overflow cells, under the key None) is left alone."""
    return {k: unescape(v) for k, v in row.items()}
