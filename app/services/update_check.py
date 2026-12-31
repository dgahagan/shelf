"""The check for a newer Shelf: once a day by itself, or when a person asks.

The daily check is off unless a server admin turned it on. Only then does Shelf
ask GitHub for its newest releases by itself, and only then do Home and the bell
name a newer version. **Check now** asks once, whether the daily check is on or
off, and leaves the switch as it was. The request carries no installed version,
no token and nothing about the library.

Four rows in `settings`, for the whole server:

- `update_check`: the daily check. `1` is on. Anything else, or no row, is off.
- `update_check_tried`: when Shelf last asked, for either reason, in seconds
  since the epoch. It is written before the request, so a crash or a second
  caller repeats nothing.
- `update_check_result`: `ok`, `unreachable` or `unusable`. No row while a
  request is open.
- `update_check_answer`: the last usable answer, as JSON. `version` and `notes`
  are the newest release. `earlier` lists the releases between it and the
  version that ran, `reaches` is the oldest version from which that list has no
  gap, and `at` is when Shelf asked. Versions of Shelf before 0.182.0 wrote and
  read only the first two, so the others may be absent. The notes are stored as
  GitHub sent them and reduced when shown.

One row in `user_settings` for each server admin: `update_check_dismissed`, the
version whose card that person took off Home.

Nothing here logs. `check` and `run_if_due` open their own connections; the
other functions take the caller's.
"""

import asyncio
import json
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone

import httpx

from app import config
from app import version as shelf_version
from app.database import get_db, set_setting
from app.live_user import require_live_user
from app.services import openlibrary, outbound, release_notes, user_settings
from app.version import Build

DAY = 86400
MINUTE = 60

#: The whole request, connection to last byte. HTTPX's own limit starts again
#: with each piece of data.
TOTAL_SECONDS = 10
#: One page of a hundred releases, GitHub's largest: 384 KB on 2026-12-31.
MAX_BYTES = 2 * 1024 * 1024
#: An attempt older than this without a result has died: its answer is not coming.
OPEN_SECONDS = 2 * TOTAL_SECONDS

UPGRADE_URL = "https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md"


def is_on(db) -> bool:
    return _stored(db, "update_check") == "1"


def set_enabled(db, on: bool) -> None:
    """Save the switch. Off forgets the answer but keeps the time of the last
    attempt, so that off and on again buys no second request."""
    if on:
        set_setting(db, "update_check", "1")
    else:
        db.execute("DELETE FROM settings WHERE key IN ('update_check', 'update_check_answer')")
        # No result means that a request is still open (`State.is_waiting`), so a
        # forgotten one leaves a word that no reader knows.
        if _stored(db, "update_check_tried") is not None:
            set_setting(db, "update_check_result", "forgotten")


async def run_if_due() -> None:
    """The background job's step: ask when the last attempt is a day old."""
    with get_db() as db:
        if not is_on(db):
            return
    await check(DAY)


async def check(min_age: int, *, pressed: bool = False) -> str:
    """Ask GitHub, unless Shelf asked less than `min_age` ago or the daily check
    is off. `pressed` means that a person asked: then the switch does not matter.

    Returns `claimed` when it asked, else `off` or `wait`.
    """
    build = shelf_version.current()  # may log, so before a connection opens
    word, stamp = claim(min_age, pressed=pressed)
    if word == "claimed":
        try:
            listed = _read_answer(*await _ask())
            answer = _since(listed, build, float(stamp)) if listed else None
            result = "ok" if answer else "unusable"
        except httpx.DecodingError:
            answer, result = None, "unusable"
        except (httpx.TransportError, TimeoutError):
            answer, result = None, "unreachable"
        _save(stamp, result, answer, pressed=pressed)
    return word


def claim(min_age: int, *, pressed: bool = False) -> tuple[str, str]:
    """Take the right to ask once: `(word, stamp)`.

    The word is `claimed`, `off` or `wait`; a press never gets `off`. Only the
    caller that wrote the time may ask, and it passes the stamp back to `_save`.
    Never writes the switch.
    """
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not pressed and not is_on(db):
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


def _save(stamp: str, result: str, answer: "Answer | None", *, pressed: bool = False) -> None:
    """Store what came back, unless a backup was restored in the meantime: then
    the rows no longer belong to this attempt. The answer of a daily check is
    also dropped when that check was switched off; the answer of a press is not."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not pressed and not is_on(db):
            return
        if _stored(db, "update_check_tried") != stamp:
            return
        set_setting(db, "update_check_result", result)
        if answer:
            set_setting(db, "update_check_answer", json.dumps({
                "version": answer.version,
                "notes": answer.notes,
                "earlier": [{"version": version, "notes": notes} for version, notes in answer.earlier],
                "reaches": answer.reaches,
                "at": answer.at,
            }))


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


def _read_answer(status: int, body: bytes | None) -> list[tuple[str, str]] | None:
    """The version and notes of each release in GitHub's answer, newest first, or
    None when it is not usable.

    A draft, a prerelease and a tag that is no version are left out. Anything
    else that is not as expected refuses the whole answer: leaving out one
    release would show a list with a hole in it.
    """
    if status != 200 or body is None:
        return None
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, list):
        return None
    found: dict[str, str] = {}
    for entry in data:
        if not isinstance(entry, dict):
            return None
        if entry.get("draft") is not False or entry.get("prerelease") is not False:
            continue
        tag, notes = entry.get("tag_name"), entry.get("body", False)
        if not isinstance(tag, str) or not tag.startswith("v") or not _checked(tag[1:], ""):
            continue
        release = _checked(tag[1:], "" if notes is None else notes)
        if release is None:
            return None
        found.setdefault(*release)
    # GitHub orders by date, so the first one need not be the highest.
    return sorted(found.items(), key=lambda release: release_notes.parts(release[0]), reverse=True) or None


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
class Answer:
    """The stored answer. `earlier` is newest first."""

    version: str
    notes: str
    earlier: tuple[tuple[str, str], ...] = ()
    reaches: str | None = None
    at: float | None = None


def _since(listed: list[tuple[str, str]], build: Build, at: float) -> Answer:
    """What to keep of the releases GitHub listed: the newest, and those between
    it and this copy. The comparison is made here; GitHub is told no version."""
    (version, notes), *rest = listed
    if build.number is None:
        return Answer(version, notes, (), version, at)
    running = release_notes.parts(build.number)
    return Answer(
        version, notes,
        tuple(release for release in rest if release_notes.parts(release[0]) > running),
        # Older releases than the last one listed exist, but were not sent.
        max(build.number, listed[-1][0], key=release_notes.parts),
        at,
    )


@dataclass(frozen=True)
class NewerRelease:
    """One version the page lists before the update. `notes` is `reduce_notes`
    output."""

    number: str
    notes: list[tuple[str, str]]
    url: str


@dataclass(frozen=True)
class Newer:
    """A version newer than the running one, and what the version page says of
    it. `releases` is newest first and starts with `version`."""

    version: str
    running_version: str
    releases: list[NewerRelease]
    is_complete: bool  # `releases` has every version since the running one
    found: str | None  # when Shelf asked, as text, or None when not known
    release_url: str
    upgrade_url: str = UPGRADE_URL


def _newer_answer(db, build: Build) -> Answer | None:
    """The stored answer when its version is newer than this copy."""
    answer = _answer(db)
    if answer is None or build.number is None:
        return None
    if release_notes.parts(answer.version) <= release_notes.parts(build.number):
        return None
    return answer


def newest(db, build: Build) -> str | None:
    """The stored version when it is newer than this copy, for the bell. None
    while the daily check is off.

    For a page load: it leaves the release notes alone.
    """
    if not is_on(db):
        return None
    answer = _newer_answer(db, build)
    return answer.version if answer else None


def newer(db, build: Build) -> Newer | None:
    """The newer version, with the notes of every version since the running one
    that Shelf has, for the version page. It does not ask whether the daily check is on: a press may have found it.

    Compared each time it is shown, so an update takes the notice away.
    """
    answer = _newer_answer(db, build)
    if answer is None:
        return None
    # Again here: the copy that runs now may be newer than the one that asked.
    running = release_notes.parts(build.number)
    kept = [(answer.version, answer.notes),
            *(release for release in answer.earlier if release_notes.parts(release[0]) > running)]
    return Newer(
        version=answer.version,
        running_version=build.number,
        releases=[NewerRelease(number, release_notes.reduce_notes(notes), _release_url(number))
                  for number, notes in kept],
        is_complete=answer.reaches is not None and release_notes.parts(answer.reaches) <= running,
        found=_time_text(answer.at),
        release_url=_release_url(answer.version),
    )


def _release_url(number: str) -> str:
    return f"{release_notes.RELEASES_URL}/tag/v{number}"


@dataclass(frozen=True)
class State:
    """What the version page says about the last check, daily or by hand. The
    template owns the words."""

    is_on: bool  # the daily check
    tried: str | None = None  # the time of the last attempt, as text
    result: str | None = None  # `ok`, `unreachable`, `unusable`, or not known
    newest: str | None = None  # only when this copy's own version is unknown
    is_waiting: bool = False  # a request is open and its answer may still come


def state(db, build: Build) -> State:
    on = is_on(db)
    asked = _seconds(_stored(db, "update_check_tried"))
    tried = _time_text(asked)
    if tried is None:
        return State(is_on=on)
    result = _stored(db, "update_check_result")
    is_waiting = result is None and 0 <= time.time() - asked < OPEN_SECONDS
    answer = _answer(db)
    # `ok` stands for the stored answer, so without one it says nothing.
    if result not in ("ok", "unreachable", "unusable") or (result == "ok" and answer is None):
        result = None
    newest = answer.version if result == "ok" and build.number is None else None
    return State(is_on=on, tried=tried, result=result, newest=newest, is_waiting=is_waiting)


def _time_text(seconds: float | None) -> str | None:
    try:
        return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


@dataclass(frozen=True)
class HomeNotice:
    """The card on Home. It carries no notes, so Home does not reduce any."""

    version: str
    running_version: str
    upgrade_url: str = UPGRADE_URL


def home_notice(db, user_id: int, build: Build) -> HomeNotice | None:
    """None while the daily check is off, or when this person dismissed that
    version or a later one."""
    version = newest(db, build)
    if version is None or is_dismissed(db, user_id, version):
        return None
    return HomeNotice(version, build.number)


def is_dismissed(db, user_id: int, version: str) -> bool:
    """Did this person take the card for `version`, or a later one, off Home?"""
    dismissed = _dismissed(db, user_id)
    return dismissed is not None and release_notes.parts(version) <= dismissed


def dismiss(db, user_id: int, version: str) -> None:
    """Take the card for `version` off this person's Home.

    Call it inside `BEGIN IMMEDIATE`. While the daily check is off Home has no
    card, so this saves nothing. The version comes from a form: one that is
    malformed, newer than the stored answer or already covered saves nothing.
    """
    if not is_on(db):
        return
    answer = _answer(db)
    if answer is None or _checked(version, "") is None:
        return
    number = release_notes.parts(version)
    dismissed = _dismissed(db, user_id)
    if number > release_notes.parts(answer.version) or (dismissed is not None and number <= dismissed):
        return
    require_live_user(db, user_id)
    user_settings.put(db, user_id, "update_check_dismissed", version)


def _dismissed(db, user_id: int) -> tuple[int, ...] | None:
    version = release_notes.row_text(db.execute(
        "SELECT typeof(value) AS kind, CAST(value AS BLOB) AS raw FROM user_settings "
        "WHERE user_id = ? AND key = 'update_check_dismissed'", (user_id,)
    ).fetchone())
    return release_notes.parts(version) if _checked(version, "") else None


def _answer(db) -> Answer | None:
    """The stored answer, or None when the row does not hold a usable one. The
    row is checked like a fresh answer. The switch is not read here: whoever
    feeds a notice does that.

    What an older Shelf did not write, or what is damaged beside a good version,
    is left out: the page then says that the list may have a gap.
    """
    value = _stored(db, "update_check_answer")
    if value is None:
        return None
    try:
        data = json.loads(value)
    except (ValueError, RecursionError):
        return None
    newest = _checked(data.get("version"), data.get("notes")) if isinstance(data, dict) else None
    if newest is None:
        return None
    at = data.get("at")
    answer = Answer(*newest, at=at if type(at) in (int, float) else None)
    earlier, reaches = data.get("earlier"), data.get("reaches")
    if not isinstance(earlier, list) or _checked(reaches, "") is None:
        return answer
    kept = [_checked(entry.get("version"), entry.get("notes")) if isinstance(entry, dict) else None
            for entry in earlier]
    return answer if None in kept else replace(answer, earlier=tuple(kept), reaches=reaches)


def _stored(db, key: str) -> str | None:
    return release_notes.row_text(db.execute(
        "SELECT typeof(value) AS kind, CAST(value AS BLOB) AS raw FROM settings WHERE key = ?", (key,)
    ).fetchone())


def _seconds(value: str | None) -> float | None:
    try:
        return None if value is None else float(value)
    except ValueError:
        return None
