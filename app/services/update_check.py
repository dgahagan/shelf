"""The optional check for a newer Shelf. Off unless a server admin turned it on.

Once a day Shelf asks GitHub for its newest release. The request carries no
installed version, no token and nothing about the library.

Four rows in `settings`, for the whole server:

- `update_check`: `1` is on. Anything else, or no row, is off.
- `update_check_tried`: when Shelf last asked, in seconds since the epoch. It
  is written before the request, so a crash or a second caller repeats nothing.
- `update_check_result`: `ok`, `unreachable` or `unusable`. No row while a
  request is open.
- `update_check_answer`: the last usable answer, as JSON with `version` and
  `notes`. The notes are stored as GitHub sent them and reduced when shown.

One row in `user_settings` for each server admin: `update_check_dismissed`, the
version whose card that person took off Home.

Nothing here logs. `check` and `run_if_due` open their own connections; the
other functions take the caller's.
"""

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

from app import config
from app.database import get_db, set_setting
from app.live_user import require_live_user
from app.services import openlibrary, outbound, release_notes, user_settings
from app.version import Build

DAY = 86400
MINUTE = 60

#: The whole request, connection to last byte. HTTPX's own limit starts again
#: with each piece of data.
TOTAL_SECONDS = 10
MAX_BYTES = 64 * 1024

UPGRADE_URL = "https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md"


def is_on(db) -> bool:
    return _stored(db, "update_check") == "1"


def set_enabled(db, on: bool) -> None:
    """Save the switch. Off forgets the answer but keeps the time of the last
    attempt, so that off and on again buys no second request."""
    if on:
        set_setting(db, "update_check", "1")
    else:
        db.execute(
            "DELETE FROM settings WHERE key IN "
            "('update_check', 'update_check_result', 'update_check_answer')"
        )


async def run_if_due() -> None:
    """The background job's step: ask when the last attempt is a day old."""
    with get_db() as db:
        if not is_on(db):
            return
    await check(DAY)


async def check(min_age: int) -> str:
    """Ask GitHub, unless the check is off or was tried less than `min_age` ago.

    Returns `claimed` when it asked, else `off` or `wait`.
    """
    word, stamp = claim(min_age)
    if word == "claimed":
        try:
            answer = _read_answer(*await _ask())
            result = "ok" if answer else "unusable"
        except httpx.DecodingError:
            answer, result = None, "unusable"
        except (httpx.TransportError, TimeoutError):
            answer, result = None, "unreachable"
        _save(stamp, result, answer)
    return word


def claim(min_age: int) -> tuple[str, str]:
    """Take the right to ask once: `(word, stamp)`.

    The word is `claimed`, `off` or `wait`. Only the caller that wrote the time
    may ask, and it passes the stamp back to `_save`.
    """
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not is_on(db):
            return "off", ""
        now = time.time()
        tried = _seconds(_stored(db, "update_check_tried"))
        # A time in the future means the clock went back: ask again.
        if tried is not None and 0 <= now - tried < min_age:
            return "wait", ""
        stamp = repr(now)
        set_setting(db, "update_check_tried", stamp)
        db.execute("DELETE FROM settings WHERE key = 'update_check_result'")
    return "claimed", stamp


def _save(stamp: str, result: str, answer: tuple[str, str] | None) -> None:
    """Store what came back, unless the check was switched off or a backup was
    restored in the meantime. Then the rows no longer belong to this attempt."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not is_on(db) or _stored(db, "update_check_tried") != stamp:
            return
        set_setting(db, "update_check_result", result)
        if answer:
            version, notes = answer
            set_setting(db, "update_check_answer", json.dumps({"version": version, "notes": notes}))


async def _ask() -> tuple[int, bytes | None]:
    """The one request: the status, and the body or None when it is too large."""
    async with asyncio.timeout(TOTAL_SECONDS):
        async with httpx.AsyncClient(timeout=TOTAL_SECONDS) as client:
            resp, body = await outbound.fetch_capped(
                client,
                config.update_check_url(),
                max_bytes=MAX_BYTES,
                retries=0,
                follow_redirects=False,
                headers={"User-Agent": openlibrary.USER_AGENT},
            )
    return resp.status_code, body


def _read_answer(status: int, body: bytes | None) -> tuple[str, str] | None:
    """The version and notes in GitHub's answer, or None when it is not usable."""
    if status != 200 or body is None:
        return None
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        return None
    tag, notes = data.get("tag_name"), data.get("body", False)
    if not isinstance(tag, str) or not tag.startswith("v"):
        return None
    return _checked(tag[1:], "" if notes is None else notes)


def _checked(version, notes) -> tuple[str, str] | None:
    """Both values when they are safe to use, else None. Fresh and stored
    answers pass through here alike."""
    if not isinstance(version, str) or not release_notes.NUMBER.fullmatch(version):
        return None
    if not isinstance(notes, str):
        return None
    try:
        notes.encode("utf-8")  # JSON can carry half a character
    except UnicodeEncodeError:
        return None
    return version, notes


@dataclass(frozen=True)
class Newer:
    """A version newer than the running one. `notes` is `reduce_notes` output."""

    version: str
    running_version: str
    notes: list[tuple[str, str]]
    release_url: str
    upgrade_url: str


def _newer_answer(db, build: Build) -> tuple[str, str] | None:
    """The stored version and notes when the version is newer than this copy."""
    answer = _answer(db)
    if answer is None or build.number is None:
        return None
    if release_notes.parts(answer[0]) <= release_notes.parts(build.number):
        return None
    return answer


def newest(db, build: Build) -> str | None:
    """The stored version when it is newer than this copy, else None.

    For a page load: it leaves the release notes alone.
    """
    answer = _newer_answer(db, build)
    return answer[0] if answer else None


def newer(db, build: Build) -> Newer | None:
    """`newest`, with its notes and links.

    Compared each time it is shown, so an update takes the notice away.
    """
    answer = _newer_answer(db, build)
    if answer is None:
        return None
    version, notes = answer
    return Newer(
        version=version,
        running_version=build.number,
        notes=release_notes.reduce_notes(notes),
        release_url=f"{release_notes.RELEASES_URL}/tag/v{version}",
        upgrade_url=UPGRADE_URL,
    )


@dataclass(frozen=True)
class State:
    """What the version page says about the check. The template owns the words."""

    is_on: bool
    tried: str | None = None  # the time of the last attempt, as text
    result: str | None = None  # `ok`, `unreachable`, `unusable`, or not known
    newest: str | None = None  # only when this copy's own version is unknown


def state(db, build: Build) -> State:
    if not is_on(db):
        return State(is_on=False)
    try:
        tried = datetime.fromtimestamp(
            _seconds(_stored(db, "update_check_tried")), timezone.utc
        ).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError, OverflowError, OSError):
        return State(is_on=True)
    result = _stored(db, "update_check_result")
    answer = _answer(db)
    # `ok` stands for the stored answer, so without one it says nothing.
    if result not in ("ok", "unreachable", "unusable") or (result == "ok" and answer is None):
        result = None
    newest = answer[0] if result == "ok" and build.number is None else None
    return State(is_on=True, tried=tried, result=result, newest=newest)


def home_notice(db, user_id: int, build: Build) -> Newer | None:
    """`newer()`, unless this person dismissed that version or a later one."""
    notice = newer(db, build)
    if notice is None or is_dismissed(db, user_id, notice.version):
        return None
    return notice


def is_dismissed(db, user_id: int, version: str) -> bool:
    """Did this person take the card for `version`, or a later one, off Home?"""
    dismissed = _dismissed(db, user_id)
    return dismissed is not None and release_notes.parts(version) <= dismissed


def dismiss(db, user_id: int, version: str) -> None:
    """Take the card for `version` off this person's Home.

    Call it inside `BEGIN IMMEDIATE`. The version comes from a form: one that is
    malformed, newer than the stored answer or already covered saves nothing.
    """
    answer = _answer(db)
    if answer is None or _checked(version, "") is None:
        return
    number = release_notes.parts(version)
    dismissed = _dismissed(db, user_id)
    if number > release_notes.parts(answer[0]) or (dismissed is not None and number <= dismissed):
        return
    require_live_user(db, user_id)
    user_settings.put(db, user_id, "update_check_dismissed", version)


def _dismissed(db, user_id: int) -> tuple[int, ...] | None:
    version = _text(db.execute(
        "SELECT typeof(value) AS kind, CAST(value AS BLOB) AS raw FROM user_settings "
        "WHERE user_id = ? AND key = 'update_check_dismissed'", (user_id,)
    ).fetchone())
    return release_notes.parts(version) if _checked(version, "") else None


def _answer(db) -> tuple[str, str] | None:
    """The stored version and notes, or None when the check is off or the row
    does not hold a usable answer. The row is checked like a fresh answer."""
    value = _stored(db, "update_check_answer")
    if not is_on(db) or value is None:
        return None
    try:
        data = json.loads(value)
    except (ValueError, RecursionError):
        return None
    return _checked(data.get("version"), data.get("notes")) if isinstance(data, dict) else None


def _stored(db, key: str) -> str | None:
    return _text(db.execute(
        "SELECT typeof(value) AS kind, CAST(value AS BLOB) AS raw FROM settings WHERE key = ?", (key,)
    ).fetchone())


def _text(row) -> str | None:
    """The row's text, or None. A hand-edited row can hold anything: bytes, or
    text that is not UTF-8, which the driver would raise on."""
    if row is None or row["kind"] != "text":
        return None
    try:
        return row["raw"].decode("utf-8")
    except UnicodeDecodeError:
        return None


def _seconds(value: str | None) -> float | None:
    try:
        return None if value is None else float(value)
    except ValueError:
        return None
