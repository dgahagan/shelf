"""Settings of the Kavita connection, and the sync that brings ebooks to Shelf.

A sync reads everything it was told to read first and writes afterwards: a book
that moved to another library of Kavita is then found again, and a server that
stops answering changes nothing.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

import httpx

from app import household, i18n
from app.config import HTTP_TIMEOUT
from app.database import get_db
from app.services import (audiobookshelf, cover_fill, covers, kavita_client, kavita_records, outbound,
                          sendable, server_settings, stored_credential)
from app.services.item_write import ItemValueError
from app.services.kavita_client import Book, Kavita, KavitaError, KavitaRefused, KavitaUnreachable

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str, str], Awaitable[None]]

INTERVALS = {"off": None, "daily": 86400, "weekly": 604800}
#: A big library can take Kavita longer than a metadata service.
_TIMEOUT = httpx.Timeout(HTTP_TIMEOUT, read=60)
_LINK_BATCH = 50
#: Covers in a row that may get no answer before the rest is left to the next sync.
_MAX_COVER_FAILURES = 3

_lock = asyncio.Lock()


class KavitaBusy(KavitaError):
    """Another sync is running."""


def clean_url(value: str | None) -> str:
    return server_settings.clean_url(
        value, KavitaError, invalid=i18n.gettext("Kavita URL is invalid"),
        scheme=i18n.gettext("Kavita URL must use http:// or https://"))


# --- settings ----------------------------------------------------------------


def _excluded(db) -> set[int]:
    try:
        ids = json.loads(server_settings.read(db, "kavita_excluded_libraries") or "[]")
    except ValueError:
        return set()
    return {i for i in ids if isinstance(i, int)} if isinstance(ids, list) else set()


def _library_names(db) -> dict[int, str]:
    try:
        names = json.loads(server_settings.read(db, "kavita_library_names") or "{}")
        return {int(library_id): str(name) for library_id, name in names.items()}
    except (ValueError, AttributeError):
        return {}


def _interval(db) -> str:
    # No choice yet means daily: new ebooks should appear by themselves.
    stored = server_settings.read(db, "kavita_sync_interval")
    return stored if stored in INTERVALS else "daily"


def _last_run(db) -> dict[str, Any] | None:
    """When a sync last ran, by hand or by the job, why it failed (or None), when
    one last came to its end, and whether this one was `cut` off (page closed). `kavita_last_sync` cannot say this: saving the
    first key sets it, too."""
    try:
        run = json.loads(server_settings.read(db, "kavita_last_run") or "{}")
        return {"at": float(run["at"]), "error": run["error"], "good": run["good"],
                "cut": bool(run.get("cut"))}
    except (ValueError, KeyError, TypeError):
        return None


def _remember_run(db, error: str | None = None, *, cut: bool = False) -> None:
    now = time.time()
    good = now if error is None and not cut else (_last_run(db) or {}).get("good")
    server_settings.write(db, "kavita_last_run", json.dumps({"at": now, "error": error, "good": good, "cut": cut}))


def configuration() -> dict[str, Any]:
    with get_db() as db:
        key = server_settings.read_secret(db, "kavita_api_key")
        return {
            "url": server_settings.read(db, "kavita_url"),
            "public_url": server_settings.read(db, "kavita_public_url"),
            "api_key": key,
            "api_key_saved": bool(key),
            "excluded": _excluded(db),
            "interval": _interval(db),
            "last_run": _last_run(db),
        }


def save_configuration(*, url: str, public_url: str = "", api_key: str = "",
                       clear_api_key: bool = False) -> None:
    server = clean_url(url)
    public = clean_url(public_url)
    typed = api_key.strip()
    if not clear_api_key and (why := sendable.refusal(i18n.gettext("Auth key"), typed)):
        raise KavitaError(why)
    with get_db() as db:
        # The check and the writes share one lock (G18). The raw row answers
        # "is one stored": decrypting here could log under the lock (G3).
        db.execute("BEGIN IMMEDIATE")
        if stored_credential.save_would_move(
            server, server_settings.read(db, "kavita_url"),
            stored=bool(server_settings.read(db, "kavita_api_key")), typed=bool(typed),
            cleared=clear_api_key,
        ):
            raise KavitaError(i18n.gettext(
                'Changing the address needs the auth key again. Enter it, or tick '
                '"Remove saved auth key". Nothing was saved.'
            ))
        server_settings.write(db, "kavita_url", server)
        server_settings.write(db, "kavita_public_url", public)
        server_settings.write_secret(db, "kavita_api_key", typed, clear=clear_api_key)
        if typed and not server_settings.read(db, "kavita_last_sync"):
            # The first automatic sync comes a day later, so that a person can
            # choose the libraries before anything is added.
            server_settings.write(db, "kavita_last_sync", str(time.time()))


def save_schedule(interval: str) -> None:
    if interval not in INTERVALS:
        raise KavitaError(i18n.gettext("Invalid sync interval"))
    with get_db() as db:
        server_settings.write(db, "kavita_sync_interval", interval)


def save_library_selection(included: dict[int, bool], household_id: int | None = None) -> None:
    """Store the libraries that are left out, and the library of Shelf to fill. A
    choice for a library that is not in `included` stays."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if household_id is not None:
            if household_id not in household.all_household_ids(db):
                raise KavitaError(_no_household_text())
            server_settings.write(db, "kavita_household", str(household_id))
        kept = _excluded(db) - included.keys()
        left_out = {library_id for library_id, wanted in included.items() if not wanted}
        server_settings.write(db, "kavita_excluded_libraries", json.dumps(sorted(kept | left_out)))


def _no_household_text() -> str:
    return i18n.gettext("The library that Kavita syncs into no longer exists. Choose another one "
                        "under Manage Libraries.")


def _target(db) -> int | None:
    """The household the sync fills, or None when the chosen one is gone."""
    known = household.all_household_ids(db)
    stored = server_settings.read(db, "kavita_household")
    if not stored:
        return min(known, default=None)
    return next((hid for hid in known if str(hid) == stored), None)


def _server_and_key(config: dict[str, Any]) -> tuple[str, str]:
    server, key = clean_url(config["url"]), config["api_key"]
    if not server or not key:
        raise KavitaError(i18n.gettext("Kavita URL and auth key are required"))
    return server, key


async def test_connection(*, url: str | None = None, api_key: str | None = None) -> int:
    """How many ebook libraries this address and key show. A blank value stands for
    the saved one, but a saved key only goes to the saved address."""
    config = configuration()
    typed = (api_key or "").strip()
    sent = clean_url(url)
    if not typed:
        if not stored_credential.may_use_stored(sent, config["url"]) and config["api_key"]:
            raise KavitaError(i18n.gettext(
                "The saved auth key is only used with the saved address. "
                "Enter the auth key to test a different one."
            ))
        sent = ""  # the stored address itself, not the caller's spelling of it
    server, key = _server_and_key({"url": sent or config["url"], "api_key": typed or config["api_key"]})
    async with httpx.AsyncClient(timeout=_TIMEOUT) as http:
        return sum(row["books"] for row in await Kavita(http, server, key).libraries())


async def discover_libraries() -> dict[str, Any]:
    """The ebook libraries with their ticks, the number of other libraries, and
    where the ebooks go."""
    config = configuration()
    server, key = _server_and_key(config)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as http:
        rows = await Kavita(http, server, key).libraries()
    with get_db() as db:
        households = [dict(row) for row in db.execute("SELECT id, name FROM households ORDER BY id")]
        target = _target(db)
    return {
        "libraries": [{"id": row["id"], "name": row["name"], "included": row["id"] not in config["excluded"]}
                      for row in rows if row["books"]],
        "left_out": sum(not row["books"] for row in rows),
        "households": households,
        "household": target,
    }


# --- the sync ----------------------------------------------------------------


async def sync(on_progress: ProgressCallback | None = None) -> dict[str, Any]:
    """Bring every book of the chosen libraries to Shelf.

    Returns the counts and `notes`, sentences for the reader. Raises `KavitaError`
    when nothing could be read; nothing was changed then.
    """
    if _lock.locked():
        raise KavitaBusy(i18n.gettext("A Kavita sync is already running. Wait until it has finished."))
    async with _lock:
        config = configuration()
        server, key = _server_and_key(config)
        try:
            return await _run(server, key, config["excluded"], on_progress)
        except asyncio.CancelledError:
            with get_db() as db:
                _remember_run(db, cut=True)
            raise
        except Exception as exc:
            with get_db() as db:
                _remember_run(db, str(exc) if isinstance(exc, KavitaError) else failed_text())
            raise


def failed_text() -> str:
    return i18n.gettext("Kavita sync failed — check server logs")


async def _run(server: str, key: str, excluded: set[int],
               on_progress: ProgressCallback | None) -> dict[str, Any]:
    with get_db() as db:
        target = _target(db)
    if target is None:
        raise KavitaError(_no_household_text())
    async with httpx.AsyncClient(timeout=_TIMEOUT) as http:
        kavita = Kavita(http, server, key)
        read = await _read_libraries(kavita, excluded)
        # No user in scope: the sync reads as the library, private items too.
        # Both scopes enclose every connection below (G174).
        with household.household_scope(target), household.user_scope(None):
            return await _store(kavita, read, on_progress)


async def _read_libraries(kavita: Kavita, excluded: set[int]) -> dict[str, Any]:
    """`books`, the libraries that were read to the end as `complete`, `errors`, the
    names of all ebook libraries in Kavita as `listed`, and `excluded`."""
    shown = [row for row in await kavita.libraries() if row["books"]]
    read: dict[str, Any] = {"books": [], "complete": [], "errors": 0, "excluded": excluded,
                            "listed": {row["id"]: row["name"] for row in shown}}
    last_error, unread = None, 0
    libraries = [row for row in shown if row["id"] not in excluded]
    for library in libraries:
        try:
            found = await kavita.books(library["id"])
        except (KavitaRefused, KavitaUnreachable):
            raise
        except KavitaError as exc:
            logger.warning("Could not read Kavita library %s: %s", library["id"], exc)
            read["errors"] += 1
            last_error, unread = exc, unread + 1
            continue
        read["books"] += found.books
        read["errors"] += found.failed
        if not found.failed:
            read["complete"].append(library)
    if last_error is not None and unread == len(libraries):
        raise last_error
    return read


async def _store(kavita: Kavita, read: dict[str, Any],
                 on_progress: ProgressCallback | None) -> dict[str, Any]:
    stats: dict[str, Any] = {"created": 0, "adopted": 0, "updated": 0, "unchanged": 0,
                             "skipped": 0, "in_trash": 0, "missing": 0, "errors": read["errors"], "notes": []}
    books: list[Book] = read["books"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        matcher = kavita_records.Matcher(db, books)
    cover_failures = 0
    for current, book in enumerate(books, start=1):
        item_id = None
        if not book.title:
            status = "skipped"
        else:
            try:
                with get_db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    result = matcher.store(db, book)
                status, item_id = result["action"], result["item_id"]
            except ItemValueError as exc:
                logger.warning("Skipping Kavita chapter %s: %s", book.chapter_id, exc)
                status = "skipped"
            except Exception:
                logger.exception("Could not store Kavita chapter %s", book.chapter_id)
                status = "errors"
        stats[status] += 1
        # A cover is a write too, so an item in Trash gets none (G85).
        if item_id is not None and status != "in_trash" and cover_failures < _MAX_COVER_FAILURES:
            answered = await _add_cover(kavita, item_id, book.chapter_id)
            cover_failures = 0 if answered else cover_failures + 1
        if on_progress is not None:
            await on_progress(current, len(books), book.title or i18n.gettext("Book without a title"),
                              "error" if status == "errors" else status)
        await asyncio.sleep(0)  # let requests in between two books
    _note_missing(read, stats)
    await _link_new(on_progress)
    with get_db() as db:
        server_settings.write(db, "kavita_last_sync", str(time.time()))
        _remember_run(db)
    return stats


def _note_missing(read: dict[str, Any], stats: dict[str, Any]) -> None:
    with_books = {book.library_id for book in read["books"]}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        # Asked after the books were stored: one that moved to another library
        # does not belong to this one any more.
        had_books = kavita_records.libraries_with_books(db)
        emptied = [row for row in read["complete"]
                   if row["id"] not in with_books and row["id"] in had_books]
        kavita_records.mark_missing(
            db, [row["id"] for row in read["complete"] if row not in emptied],
            (book.chapter_id for book in read["books"]))
        stats["missing"] = kavita_records.count_missing(db)
        # Kavita leaves a library out of its list when the user may not see it any
        # more. Its name is then known only from an earlier sync.
        names = {**_library_names(db), **read["listed"]}
        server_settings.write(db, "kavita_library_names", json.dumps(names))
        gone = had_books - read["listed"].keys() - read["excluded"]
        emptied += sorted(({"id": one, "name": names.get(one) or i18n.gettext("Unnamed library")} for one in gone),
                          key=lambda row: (row["name"].casefold(), row["id"]))
    # Taking a right away in Kavita looks like either.
    stats["notes"] += [
        i18n.gettext("Kavita shows no books in %(library)s. Check that the Kavita user may see this library.")
        % {"library": row["name"]} for row in emptied]


async def _link_new(on_progress: ProgressCallback | None = None) -> None:
    """Link the new ebooks to the paper book and the audiobook. Only new ones, so a
    link that a person removed stays removed. The mark stays until it is done, so a
    sync that was cut off leaves it to the next one."""
    with get_db() as db:
        pending = kavita_records.link_pending(db)
    for start in range(0, len(pending), _LINK_BATCH):
        batch = pending[start:start + _LINK_BATCH]
        if on_progress is not None:
            await on_progress(start, len(pending), "", "linking")
        await asyncio.to_thread(audiobookshelf.auto_link, batch)
        with get_db() as db:
            kavita_records.linked(db, batch)


async def _add_cover(kavita: Kavita, item_id: int, chapter_id: int) -> bool:
    """Give the item its cover if it has none. False when no answer came back."""
    try:
        seen = cover_fill.read(item_id)
        if seen is None or seen["cover_path"]:
            return True
        response, body = await outbound.fetch_capped(
            kavita.http, max_bytes=covers.MAX_COVER_SIZE, retries=0, **kavita.cover_request(chapter_id))
        if response.status_code == 200 and body:
            cover_fill.attach(seen, body, same=("media_type",), touch=True, min_size=covers.MIN_COVER_SIZE)
    except httpx.HTTPError as exc:
        # The kind alone: the text of such an error can hold a header.
        logger.warning("No cover for Kavita chapter %s: %s", chapter_id, type(exc).__name__)
        return False
    except Exception:
        logger.exception("Could not store the cover of Kavita chapter %s", chapter_id)
    return True


async def scheduled_sync() -> bool:
    """Sync if it is time to. Returns whether it did; raises when it failed."""
    with get_db() as db:
        seconds = INTERVALS[_interval(db)]
        last = server_settings.read(db, "kavita_last_sync")
        ready = bool(server_settings.read(db, "kavita_url") and server_settings.read(db, "kavita_api_key"))
    if seconds is None or not ready or time.time() - _stamp(last) < seconds:
        return False
    try:
        stats = await sync()
    except KavitaBusy:
        return False
    for note in stats["notes"]:
        logger.warning("Periodic Kavita sync: %s", note)
    logger.info("Periodic Kavita sync completed: %s", {k: v for k, v in stats.items() if k != "notes"})
    return True


def _stamp(value: str) -> float:
    try:
        stamp = float(value)
    except ValueError:
        return 0.0
    # A stamp from the future (the clock was set back) must not stop the job.
    return stamp if stamp <= time.time() + 60 else 0.0


# --- links -------------------------------------------------------------------


def item_urls(db, item_ids: Iterable[int]) -> dict[int, str]:
    """The page in Kavita for each item that is there, in one read. Needs no key."""
    try:
        base = clean_url(server_settings.read(db, "kavita_public_url")) or clean_url(
            server_settings.read(db, "kavita_url"))
    except KavitaError:
        return {}
    if not base:
        return {}
    return {
        item_id: kavita_client.page_url(base, row["library_id"], row["series_id"], row["chapter_id"])
        for item_id, row in kavita_records.places(db, item_ids).items()
    }
