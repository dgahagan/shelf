"""Which version of Shelf this is, read from the changelog that ships with it.

The version is the changelog's top release heading. A build is that release only
when the RELEASE file beside `app/` holds the matching tag, and only the publish
workflow writes one. Everything else is built from source and may hold newer code.

Standard library only: `python -m app.version` runs without Shelf's dependencies.
"""

import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("app.version")

_ROOT = Path(__file__).resolve().parent.parent
CHANGELOG_PATH = _ROOT / "CHANGELOG.md"
RELEASE_PATH = _ROOT / "RELEASE"

_HEADING = re.compile(r"^## \[(\d+\.\d+\.\d+)\] - (\d{4}-\d{2}-\d{2})\s*$", re.ASCII)
_LINK_DEFINITION = re.compile(r"^\[[^\]]+\]: ")


@dataclass(frozen=True)
class Release:
    """One version in the changelog. `body` is its notes, as written."""

    number: str
    date: str
    body: str


@dataclass(frozen=True)
class Build:
    """The running copy. `releases` is newest first, and empty when unknown."""

    number: str | None
    is_release: bool
    releases: tuple[Release, ...]

    @property
    def label(self) -> str | None:
        """`0.1.0`, or `0.1.0+source` for a source build, or None when unknown."""
        if self.number is None:
            return None
        return self.number if self.is_release else f"{self.number}+source"


# Read once: the running code dates from the start, so a changelog that changes
# under a running server must not change the version it shows.
_build: Build | None = None


def current() -> Build:
    """This copy's version. Never raises; an unreadable changelog is unknown."""
    global _build
    if _build is None:
        _build = _read()
    return _build


def _read() -> Build:
    try:
        releases = _split(CHANGELOG_PATH.read_text(encoding="utf-8"))
        problem = "it has no release heading"
    except (OSError, ValueError) as exc:
        releases = ()
        problem = f"it cannot be read ({type(exc).__name__})"
    if not releases:
        logger.warning("Shelf's version is unknown: %s: %s", CHANGELOG_PATH.name, problem)
        return Build(None, False, ())
    number = releases[0].number
    return Build(number, _stamp() == f"v{number}", releases)


def _stamp() -> str:
    """The tag this image was built for, or nothing for a source build."""
    try:
        return RELEASE_PATH.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def _split(text: str) -> tuple[Release, ...]:
    releases = []
    heading = None
    body: list[str] = []

    def close():
        if heading:
            releases.append(Release(heading[1], heading[2], "\n".join(body).strip("\n")))

    for line in text.split("\n"):
        # Another section, or the link definitions at the foot of the file.
        if line.startswith("## ") or _LINK_DEFINITION.match(line):
            close()
            heading = _HEADING.match(line)
            body = []
        elif heading:
            body.append(line)
    close()
    return tuple(releases)


if __name__ == "__main__":
    label = current().label
    print(label or "unknown")
    sys.exit(0 if label else 1)
