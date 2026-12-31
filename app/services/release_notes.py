"""Which version ran here before this one, and what changed since.

Two rows in `settings`, for the whole server: `app_version` is the version that
last started on this database, `app_version_previous` the one before it.

The notes come out of the changelog as (kind, text) pairs of plain text. They
are never HTML, so a template prints them with its normal escaping.
"""

import logging
import re
from dataclasses import dataclass

from app.database import get_db, set_setting
from app.version import Build

logger = logging.getLogger(__name__)

RELEASES_URL = "https://github.com/dgahagan/shelf/releases"
CHANGELOG_URL = "https://github.com/dgahagan/shelf/blob/main/CHANGELOG.md"

#: How many versions the page lists: every one since the last update, within these.
MIN_SHOWN = 5
MAX_SHOWN = 50

NUMBER = re.compile(r"\d{1,9}\.\d{1,9}\.\d{1,9}", re.ASCII)
# The text can come from outside: the pattern must not search again from every `[`.
# *words*, but not the star in "2 * 3" or "a*b".
_EMPHASIS = re.compile(r"(?<![\w*])\*(?=\S)([^*]*[^*\s])\*(?![\w*])")
_LINK = re.compile(r"\[([^\[\]]*)\]\((?:[^()]|\([^()]*\))*\)")


def _stored(db) -> dict[str, str]:
    """Both rows, read in one statement so that they belong together."""
    rows = db.execute(
        "SELECT key, typeof(value) AS kind, CAST(value AS BLOB) AS raw FROM settings "
        "WHERE key IN ('app_version', 'app_version_previous')"
    ).fetchall()
    return {row["key"]: row_text(row) for row in rows}


def row_text(row) -> str | None:
    """The text of a row read as `kind` (its `typeof`) and `raw` (its bytes), or
    None. A hand-edited row can hold anything: bytes, or text that is not UTF-8,
    which the driver would raise on."""
    if row is None or row["kind"] != "text":
        return None
    try:
        return row["raw"].decode("utf-8")
    except UnicodeDecodeError:
        return None


def parts(number: str) -> tuple[int, ...]:
    return tuple(int(part) for part in number.split("."))


def record_start(build: Build) -> None:
    """Remember the version that is starting. Never raises.

    The same version again writes nothing. An unknown version keeps the rows.
    """
    if build.number is None:
        return
    try:
        with get_db() as db:
            stored = _stored(db).get("app_version")
            if stored == build.number:
                return
            if stored is not None:
                set_setting(db, "app_version_previous", stored)
            set_setting(db, "app_version", build.number)
    except Exception as exc:
        # The block above is closed, so this line can reach the database log.
        logger.warning("Could not record which version of Shelf started: %s", exc)


def updated_from(db, build: Build) -> str | None:
    """The version this copy was updated from, or None when that is not known.

    A restored backup, or a start that could not write, leaves rows that do not
    describe the running copy. Then `app_version` differs and nothing is claimed.
    """
    stored = _stored(db)
    previous = stored.get("app_version_previous") or ""
    if build.number is None or stored.get("app_version") != build.number:
        return None
    if not NUMBER.fullmatch(previous) or parts(previous) >= parts(build.number):
        return None
    return previous


def reduce_notes(body: str) -> list[tuple[str, str]]:
    """One version's notes as (kind, text) pairs, in order.

    A kind is `heading`, `item`, `subitem` or `text`. Lines of one paragraph are
    joined, links keep only their words, and bold and code marks go. Anything
    else stays as written.
    """
    blocks: list[tuple[str, list[str]]] = []
    is_open = False  # whether the next plain line belongs to the last block
    for line in body.split("\n"):
        words = line.strip()
        if not words:
            is_open = False
        elif line.startswith("### "):
            blocks.append(("heading", [words[4:]]))
            is_open = False
        elif words.startswith("|"):  # a table row
            blocks.append(("text", [words]))
            is_open = False
        elif words.startswith("- "):
            blocks.append(("item" if line.startswith("- ") else "subitem", [words[2:]]))
            is_open = True
        elif is_open:
            blocks[-1][1].append(words)
        else:
            blocks.append(("text", [words]))
            is_open = True
    # Joined before the marks go: a link or a bold phrase can cross a line end.
    notes = ((kind, _strip_marks(" ".join(lines))) for kind, lines in blocks)
    return [(kind, text) for kind, text in notes if text]


def _strip_marks(text: str) -> str:
    text = _LINK.sub(r"\1", text).replace("**", "").replace("`", "")
    return _EMPHASIS.sub(r"\1", text).strip()


@dataclass(frozen=True)
class ShownRelease:
    """One version as the page prints it."""

    number: str
    date: str
    notes: list[tuple[str, str]]
    is_new: bool
    url: str


def releases_to_show(build: Build, previous: str | None) -> list[ShownRelease]:
    """The newest versions, newest first; `previous` is `updated_from()`'s answer.

    Every version newer than `previous` is new. Without one, nothing is.
    """
    new = {
        release.number for release in build.releases
        if previous is not None and parts(release.number) > parts(previous)
    }
    count = min(MAX_SHOWN, max(MIN_SHOWN, len(new)))
    return [
        ShownRelease(
            number=release.number,
            date=release.date,
            notes=reduce_notes(release.body),
            is_new=release.number in new,
            url=f"{RELEASES_URL}/tag/v{release.number}",
        )
        for release in build.releases[:count]
    ]
