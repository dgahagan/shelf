import json
import logging
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple

import httpx

from app import config, household, i18n
from app.database import get_db
from app.row_ids import SQLITE_INT_MAX
from app.services import cover_fill, covers, integration_url, outbound, publish_year, title_match
from app.services import provider_fields, sendable, title_fractions
from app.services.item_write import IdentifierInTrash, insert_item
from app.services.item_write import ItemValueError, update_item_fields
from app.services import isbn as isbn_svc
from app.services import isbn_holder, series_defaults

logger = logging.getLogger(__name__)

# The library items endpoint reports an item's series as one display string,
# "<name> #<sequence>" per series and comma-joined when there are several
# ("Discworld #3, Rincewind #1"). Shelf groups by series_name, so keeping the
# "#6" filed every volume as a series of its own, and every sync wrote it back.
# Take the first series and its sequence, the same normalisation komga_books
# makes for Komga's "<Series> (<Volume>)". A name without a numeric sequence is
# kept as it is.
_SERIES_SEQUENCE_RE = re.compile(r"^(?P<name>.+?)\s+#(?P<sequence>\d+(?:\.\d+)?)(?=,\s|$)")


def _split_series(value) -> tuple[str | None, float | None]:
    """'Discworld #3, Rincewind #1' -> ('Discworld', 3.0); 'Dune' -> ('Dune', None)."""
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return None, None
    match = _SERIES_SEQUENCE_RE.match(text)
    if match:
        return match.group("name").strip(), float(match.group("sequence"))
    return text, None


# The one URL check (D18), shared with both notification URLs. Kept under
# this name for the sync and settings routers, which validate the same shape.
validate_url = integration_url.validate_http_url


def _parse_excluded(value) -> set[str]:
    if not value:
        return set()
    try:
        return set(json.loads(value))
    except (json.JSONDecodeError, TypeError):
        return set()


def _read_setting(db, key: str):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def get_excluded_libraries() -> set[str]:
    """ABS library IDs the user has opted out of syncing (JSON setting)."""
    with get_db() as db:
        value = _read_setting(db, "abs_excluded_libraries")
    return _parse_excluded(value)


def _is_household_id(value) -> bool:
    # A JSON `true` parses to a bool, and bool is an int subclass that
    # compares equal to 1: refuse it explicitly.
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_library_households(value) -> tuple[dict[str, int], int]:
    """The stored map, and how many entries were dropped as malformed.

    A missing row reads as `{}` and drops nothing. Bad JSON or a non-object
    drops the whole value (counted as 1); an entry whose key is not a string
    or whose value is not an int is dropped and counted.
    """
    if not value:
        return {}, 0
    try:
        raw = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return {}, 1
    if not isinstance(raw, dict):
        return {}, 1
    mapping = {k: v for k, v in raw.items() if isinstance(k, str) and _is_household_id(v)}
    return mapping, len(raw) - len(mapping)


def _warn_dropped(dropped: int) -> None:
    if dropped:
        logger.warning(
            "Ignored %d malformed entr%s in the Audiobookshelf library households "
            "setting; those libraries sync to the default household",
            dropped, "y" if dropped == 1 else "ies",
        )


def get_library_households() -> dict[str, int]:
    """The ABS library id -> household id map (`abs_library_households`).

    Malformed entries read as absent, so their libraries take the default.
    """
    with get_db() as db:
        value = _read_setting(db, "abs_library_households")
    # Logged after the block has closed (G3).
    mapping, dropped = _parse_library_households(value)
    _warn_dropped(dropped)
    return mapping


class LibrarySettings(NamedTuple):
    """The ABS library settings `sync()` and Cleanup both act on."""
    excluded: set[str]
    mapping: dict[str, int]
    dropped: int

    def warn_dropped(self) -> None:
        """Log the malformed map entries. Call after the db block closes (G3)."""
        _warn_dropped(self.dropped)


def read_library_settings(db) -> LibrarySettings:
    """Excluded library ids and the library -> household map, on `db`."""
    excluded = _parse_excluded(_read_setting(db, "abs_excluded_libraries"))
    mapping, dropped = _parse_library_households(
        _read_setting(db, "abs_library_households"))
    return LibrarySettings(excluded, mapping, dropped)


def library_targets(lib_ids, mapping, household_ids) -> dict[str, int | None]:
    """The household each ABS library syncs into — the one rule.

    Absent from the map -> the default household, the lowest id. Mapped to an
    existing household -> that one. Mapped to anything else -> None (stale:
    not synced). With no households at all, every library is None. Callers
    drop excluded libraries before asking.
    """
    known = set(household_ids)
    default = min(known) if known else None
    targets: dict[str, int | None] = {}
    for lib_id in lib_ids:
        if lib_id not in mapping:
            targets[lib_id] = default
            continue
        hid = mapping[lib_id]
        targets[lib_id] = hid if _is_household_id(hid) and hid in known else None
    return targets


def _text_or_none(value) -> str | None:
    """A provider's text exactly as sent, or None when it holds no value.

    ABS sends both null and "" for an empty field. Padding is kept: trimming it
    would report stable rows as updated.
    """
    return value if isinstance(value, str) and value.strip() else None


def _seconds_or_none(value) -> float | None:
    """A length in seconds, or None when ABS sent no usable one.

    A number above zero, or a string holding one. Anything else is no length:
    a list, `true`, a negative, `NaN`, or a number SQLite cannot store.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        seconds = float(value)
    except (ValueError, OverflowError):
        return None
    return seconds if 0 < seconds <= SQLITE_INT_MAX else None  # NaN fails both


def _identifier_sent(value):
    """An ISBN or ASIN as ABS sent it, with a blank string read as missing.
    Any other value is returned, so that a bad one is still named in the log."""
    return None if isinstance(value, str) and not value.strip() else value


class _ItemOutcome(NamedTuple):
    """What `_sync_item` did, for the loop to log, count and report."""
    count: str  # the `stats` key to raise
    text: str  # the progress line
    status: str  # and its status
    item_id: int | None = None
    fetch_cover: bool = False
    warning: tuple | None = None  # `logger.warning`'s arguments


def _sync_item(*, abs_id, lib_id, title: str, media_type: str, sent: dict) -> _ItemOutcome:
    """Decide and write one ABS item, in one transaction that holds the write
    lock from before its first read (G18).

    `sent` holds the columns ABS may leave out, None for each one it did. It
    opens its own connection, so call it inside the target household's scope
    (G174) and outside any other `get_db()` block (G112). It logs and reports
    nothing: the caller does both once the lock is released (G3).
    """
    isbn = sent["isbn"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        # Physical, and LIVE FIRST (claude-R4 / codex-R1). A trashed row must
        # be seen here — the view would hide it, the ISBN-less item would
        # miss, and the next sync would insert a duplicate. But `abs_id` is a
        # plain index, not unique, so a trashed row must never win over a live
        # one sharing the id: order live rows first.
        existing = db.execute(
            """SELECT id, title, authors, narrator, isbn, series_name, series_position,
                      publisher, publish_year, description, duration_mins,
                      media_type, abs_id, abs_library_id, cover_path,
                      asin, deleted_at
               FROM items WHERE abs_id = ?
               AND household_id = (SELECT household_id FROM temp._scope)
               ORDER BY deleted_at IS NOT NULL, id LIMIT 1""",
            (abs_id,),
        ).fetchone()
        if existing is not None and existing["deleted_at"] is not None:
            # A machine re-syncing does not resurrect what a person deleted.
            # Skipped BEFORE any write (G85), and counted — never a swallowed
            # exception (G47).
            return _ItemOutcome("in_trash", title, "in_trash")

        # An ASIN an old sync stored in `isbn` is cleared even when ABS sends
        # no ISBN: it was never a person's value, and the edit form refuses it
        # (G72). Any other ISBN is kept.
        clear_isbn = (
            existing is not None
            and isbn is None
            and isbn_svc.canonical_isbn_pair(existing["isbn"]) is None
            and isbn_svc.clean_asin(existing["isbn"]) is not None
        )
        # The ISBN the row will hold after this sync. A kept one can still
        # collide, when ABS changes the item's format.
        held_isbn = isbn
        if existing is not None and isbn is None and not clear_isbn:
            held_isbn = existing["isbn"]

        # Shelf permits the same ISBN across formats, but not twice within one
        # media type. ABS IDs alone are therefore not enough to decide whether
        # an insert is safe: a manually catalogued audiobook may already occupy
        # the ISBN slot, or ABS itself may expose duplicate records for it.
        isbn_match = None
        if held_isbn is not None:
            if existing:
                isbn_match = db.execute(
                    """SELECT id, abs_id FROM items_live
                       WHERE isbn = ? AND media_type = ? AND id != ?
                       ORDER BY id LIMIT 1""",
                    (held_isbn, media_type, existing["id"]),
                ).fetchone()
            else:
                # A new book also finds an old row stored under the ISBN-10 or
                # with hyphens. A linked item looks for its exact slot only:
                # another item under an old form must not stop its updates.
                forms = isbn_holder.stored_forms(db, isbn)
                isbn_match = db.execute(
                    f"""SELECT id, abs_id FROM items_live
                       WHERE media_type = ? AND isbn IN ({", ".join("?" for _ in forms)})
                       ORDER BY isbn IS NOT ?, id LIMIT 1""",
                    (media_type, *forms, isbn),
                ).fetchone()

        if isbn_match:
            if existing or isbn_match["abs_id"]:
                return _ItemOutcome(
                    "skipped",
                    i18n.gettext("ISBN conflict with Shelf item %(id)s — %(title)s (%(isbn)s)")
                    % {"id": isbn_match["id"], "title": title, "isbn": held_isbn},
                    "skipped",
                    warning=(
                        "Skipping ABS item %s (%s): ISBN %s already belongs "
                        "to Shelf item %s for media type %s",
                        abs_id, title, held_isbn, isbn_match["id"], media_type,
                    ),
                )

            # Adopt an existing manually-added same-format item instead of
            # attempting a duplicate insert. From this point on it follows the
            # normal ABS update path.
            existing = db.execute(
                """SELECT id, title, authors, narrator, isbn, series_name, series_position,
                          publisher, publish_year, description, duration_mins,
                          media_type, abs_id, abs_library_id, cover_path,
                          asin
                   FROM items_live WHERE id = ?""",
                (isbn_match["id"],),
            ).fetchone()

        elif existing:
            # A barcode is unique per format too, and ABS can change the
            # format. So compare under the new one.
            barcode_match = db.execute(
                """SELECT other.id, other.upc FROM items_live mine
                   JOIN items_live other ON other.upc = mine.upc
                   WHERE mine.id = ? AND other.id != mine.id
                     AND other.media_type = ?
                   ORDER BY other.id LIMIT 1""",
                (existing["id"], media_type),
            ).fetchone()
            if barcode_match:
                return _ItemOutcome(
                    "skipped",
                    i18n.gettext("Barcode conflict with Shelf item %(id)s — %(title)s (%(barcode)s)")
                    % {"id": barcode_match["id"], "title": title, "barcode": barcode_match["upc"]},
                    "skipped",
                    warning=(
                        "Skipping ABS item %s (%s): barcode %s already belongs "
                        "to Shelf item %s for media type %s",
                        abs_id, title, barcode_match["upc"],
                        barcode_match["id"], media_type,
                    ),
                )

        # A bad value here is one ABS record, not the whole sync (#54) —
        # insert_item()/update_item_fields() raise ItemValueError before
        # touching SQLite, so nothing is written for this item and the loop
        # moves on. IdentifierInTrash is a subclass, so its arm comes first:
        # a trashed row (a twin with another abs_id, or one that holds the
        # ISBN this update would take) is counted as in Trash, not as an error
        # on every sync until Trash is emptied.
        try:
            if existing:
                # A value ABS sends wins; one it lacks is not written, so what
                # a person or an import stored survives. That covers an invalid
                # ISBN or ASIN, and a series name without "#<n>".
                desired = {
                    "title": title,
                    "media_type": media_type,
                    "abs_id": abs_id,
                    "abs_library_id": lib_id,
                }
                desired.update({k: v for k, v in sent.items() if v is not None})
                if clear_isbn:
                    desired["isbn"] = None
                changed = any(existing[key] != value for key, value in desired.items())
                if changed:
                    update_item_fields(db, existing["id"], desired, joins=series_defaults.SYNC)
                status = "updated" if changed else "unchanged"
                return _ItemOutcome(status, title, status, item_id=existing["id"],
                                    fetch_cover=not existing["cover_path"])

            item_id = insert_item(
                db,
                title=title,
                media_type=media_type,
                abs_id=abs_id,
                abs_library_id=lib_id,
                source="audiobookshelf",
                restore_trashed=False,
                joins=series_defaults.SYNC,
                # Pre-cleaned by the caller: an invalid ISBN or ASIN is
                # dropped, not refused (G72).
                **sent,
            )
            return _ItemOutcome("added", title, "added", item_id=item_id, fetch_cover=True)
        except IdentifierInTrash:
            return _ItemOutcome("in_trash", title, "in_trash")
        except ItemValueError as e:
            return _ItemOutcome("errors", f"{title}: {e}", "error")


async def sync(abs_url: str, abs_token: str, on_progress=None) -> dict:
    """Sync items from Audiobookshelf. Returns summary stats.

    Each included library is filed into its mapped household
    (`library_targets`), whatever household scope the caller set: the
    per-item work runs inside `household_scope(target)`, and auto-link runs
    once per target household, inside that scope. A library mapped to a
    household that does not exist is not fetched and counts one error.

    A library whose item listing fails (transport error, non-200, a body that
    is not a JSON object, or `results` that is not a list) counts one error
    and is named in one warning; the healthy libraries still sync. When every
    library tried failed, nothing is synced and `{"error": ...}` comes back
    before any progress event or auto-link. `{"error": ...}` also comes back
    when `/api/libraries` answers non-200; a `/api/libraries` request that
    fails to connect, or a body that does not parse, still raises.

    on_progress: optional async callback(current, total, title, status) for progress updates.
    """
    # `in_trash` is counted lazily, deliberately not seeded here. This loop
    # increments by `_ItemOutcome.count` — it has no "is this action known" check the
    # way the Komga and RomM loops do — so a lazy key is safe, and it keeps
    # the stats shape byte-identical until something is actually in Trash,
    # which is every sync until the delete sites are flipped. The template
    # renders the count only when it is non-zero.
    stats = {"added": 0, "updated": 0, "unchanged": 0, "skipped": 0, "errors": 0}

    if why := sendable.problem(abs_token):
        return {"error": why}
    headers = {"Authorization": f"Bearer {abs_token}"}
    # Every input on one connection. `settings` has no household column and
    # `all_household_ids` is instance-wide, so the caller's scope does not
    # matter here.
    with get_db() as db:
        lib_settings = read_library_settings(db)
        household_ids = household.all_household_ids(db)
    lib_settings.warn_dropped()
    excluded, mapping = lib_settings.excluded, lib_settings.mapping

    async with httpx.AsyncClient(timeout=30) as client:
        # Get libraries
        resp = await client.get(f"{abs_url}/api/libraries", headers=headers)
        if resp.status_code != 200:
            return {"error": i18n.gettext("Failed to connect: HTTP %(code)s") % {"code": resp.status_code}}

        # Excluded first, so an excluded library with a stale map entry is
        # simply not synced, never counted as an error (design §1).
        included = [
            lib for lib in resp.json().get("libraries", [])
            if lib.get("id") not in excluded
        ]
        targets = library_targets([lib.get("id") for lib in included], mapping, household_ids)
        libraries = []
        for lib in included:
            target = targets[lib.get("id")]
            if target is None:
                # Never fetched. Counted and named, not swallowed (G47).
                stats["errors"] += 1
                logger.warning(
                    "Skipping Audiobookshelf library %s: it is mapped to household %s, "
                    "which does not exist",
                    lib.get("id"), mapping.get(lib.get("id")),
                )
                continue
            libraries.append((lib, target))

        # First pass: fetch all library items to get total count. A single
        # large/slow library should not prevent healthy libraries from syncing.
        # Grouped by target household; a group whose libraries all failed to
        # list never appears, so it gets no auto-link either.
        groups: dict[int, list] = {}
        failed: list[tuple[str, str]] = []
        for lib, target in libraries:
            lib_id = lib["id"]
            reason = None
            try:
                resp = await client.get(
                    f"{abs_url}/api/libraries/{lib_id}/items",
                    headers=headers,
                    params={"limit": 10000},
                )
            except httpx.HTTPError as e:
                reason = type(e).__name__
            else:
                if resp.status_code != 200:
                    reason = f"HTTP {resp.status_code}"
                else:
                    try:
                        body = resp.json()
                    except ValueError:
                        body = None
                    if not isinstance(body, dict):
                        reason = "not a JSON object"
                    else:
                        results = body.get("results", [])
                        if not isinstance(results, list):
                            reason = "results is not a list"
            if reason:
                stats["errors"] += 1
                name = lib.get("name")
                name = name.strip() if isinstance(name, str) else ""
                failed.append((name or lib_id, reason))
                continue
            groups.setdefault(target, []).append((lib, results))

        # One warning for the run, outside any transaction (G3). It names every
        # failed library, which the returned message of a total failure does not.
        if failed:
            logger.warning(
                "Audiobookshelf: could not list %d of %d libraries: %s",
                len(failed), len(libraries),
                "; ".join(f"{name} ({reason})" for name, reason in failed),
            )
        # Every listing tried failed: nothing to sync, no progress, no auto-link.
        if libraries and len(failed) == len(libraries):
            return {"error": i18n.gettext(
                "Shelf could not read any Audiobookshelf library, so nothing was synced. "
                "Try again, or check the Audiobookshelf server."
            )}

        total = sum(len(results) for group in groups.values() for _, results in group)
        current = 0

        # One scope per target household, ascending; libraries keep their
        # ABS listing order inside a group. The scope encloses every
        # get_db() the item body opens (G174), so the abs_id matcher, the
        # ISBN adopt, insert_item's stamp and the cover write all land in
        # the library's household whatever the caller's scope was. No user
        # in scope: the sync reads as the library (`sees_private = 1`), so
        # a server admin who is only a viewer of the target library still
        # adopts its private rows instead of inserting a colliding twin.
        # The sync writes no personal column, so it needs no user.
        for hid in sorted(groups):
            with household.household_scope(hid), household.user_scope(None):
                for lib, results in groups[hid]:
                    lib_id = lib["id"]
                    lib_type = lib.get("mediaType", "book")

                    # Determine default media type from library name
                    lib_name = lib.get("name", "").lower()
                    if "ebook" in lib_name or "epub" in lib_name:
                        lib_default_type = "ebook"
                    elif lib_type == "podcast":
                        lib_default_type = "ebook"
                    else:
                        lib_default_type = "audiobook"

                    for item in results:
                        abs_id = item.get("id")
                        media = item.get("media", {})

                        # Determine media type per item:
                        # - Has audio files/duration → audiobook
                        # - Has ebookFormat and no audio → ebook
                        # - Otherwise use library-level default
                        num_audio = max(provider_fields.whole(media.get("numAudioFiles")) or 0, 0)
                        duration_secs = _seconds_or_none(media.get("duration"))
                        ebook_format = media.get("ebookFormat")

                        if num_audio > 0 or duration_secs:
                            media_type = "audiobook"
                        elif ebook_format and num_audio == 0:
                            media_type = "ebook"
                        else:
                            media_type = lib_default_type
                        metadata = media.get("metadata", {})

                        title = metadata.get("title")
                        current += 1
                        if not title:
                            stats["skipped"] += 1
                            if on_progress:
                                item_label = abs_id or i18n.gettext("unknown item")
                                await on_progress(
                                    current, total,
                                    i18n.gettext("Missing title — Audiobookshelf item %(item)s") % {"item": item_label},
                                    "skipped",
                                )
                            continue
                        if not abs_id:
                            stats["skipped"] += 1
                            if on_progress:
                                await on_progress(
                                    current, total,
                                    i18n.gettext("Missing Audiobookshelf item ID — %(title)s") % {"title": title},
                                    "skipped",
                                )
                            continue

                        authors = (_text_or_none(metadata.get("authorName"))
                                   or _text_or_none(metadata.get("author")))
                        narrator = _text_or_none(metadata.get("narratorName"))
                        # A provider value. Pre-cleaned per #54: the raw value
                        # survives only in the warning below. The ASIN is a different
                        # identifier and never stands in for the ISBN (G72).
                        raw_isbn = _identifier_sent(metadata.get("isbn"))
                        isbn_pair = isbn_svc.canonical_isbn_pair(raw_isbn)
                        if raw_isbn is not None and isbn_pair is None:
                            logger.warning(
                                "%s: %r is not a valid ISBN — ignored",
                                f"Audiobookshelf item {abs_id} ({title})", raw_isbn,
                            )
                        isbn = isbn_pair[0] if isbn_pair else None
                        raw_asin = _identifier_sent(metadata.get("asin"))
                        asin = isbn_svc.clean_asin(raw_asin)
                        if raw_asin is not None and asin is None:
                            logger.warning(
                                "%s: %r is not a valid ASIN — ignored",
                                f"Audiobookshelf item {abs_id} ({title})", raw_asin,
                            )
                        series_name, series_position = _split_series(metadata.get("seriesName"))
                        publisher = _text_or_none(metadata.get("publisher"))
                        # ABS often sends a full date. A value that names no year is
                        # dropped without a warning, which would repeat at every sync.
                        pub_year = publish_year.parse(metadata.get("publishedYear"))
                        description = _text_or_none(metadata.get("description"))

                        # Under a minute rounds to 0, which is no value either.
                        duration_mins = (int(duration_secs / 60) or None) if duration_secs else None

                        outcome = _sync_item(
                            abs_id=abs_id, lib_id=lib_id, title=title, media_type=media_type,
                            sent={
                                "authors": authors,
                                "narrator": narrator,
                                "isbn": isbn,
                                "series_name": series_name,
                                "series_position": series_position,
                                "publisher": publisher,
                                "publish_year": pub_year,
                                "description": description,
                                "duration_mins": duration_mins,
                                "asin": asin,
                            },
                        )
                        # The transaction has closed, so a log handler and the
                        # progress callback can write to the database (G3).
                        if outcome.warning:
                            logger.warning(*outcome.warning)
                        stats[outcome.count] = stats.get(outcome.count, 0) + 1
                        if on_progress:
                            await on_progress(current, total, outcome.text, outcome.status)

                        # A cover is downloaded only for an item without one. ABS
                        # gives no cover version, so downloading for a changed item
                        # could destroy a cover the user chose. One saved during the
                        # download is kept for the same reason (`cover_fill`).
                        if not outcome.fetch_cover:
                            continue
                        try:
                            seen = cover_fill.read(outcome.item_id)
                            if not seen or seen["cover_path"]:
                                continue
                            # Capped while streaming and validated by `attach`. No
                            # allowlist: the ABS host is admin-configured and LAN is
                            # normal (G12). One attempt, as before (retries=0).
                            cover_resp, body = await outbound.fetch_capped(
                                client,
                                f"{abs_url}/api/items/{abs_id}/cover",
                                max_bytes=covers.MAX_COVER_SIZE,
                                retries=0,
                                headers=headers,
                                params={"width": 400},
                            )
                            if cover_resp.status_code == 200:
                                cover_fill.attach(seen, body, same=("abs_id",), touch=False)
                        except Exception:
                            logger.debug("Failed to download cover for ABS item %s", abs_id, exc_info=True)

                # Auto-link inside the same scope, after the group's writes:
                # it opens its own connection, and every item's `with
                # get_db()` has committed by now (G112). Its items_live
                # reads see only this household, so no link spans two.
                _auto_link_items()

    return stats


# --- A reader's own finished listens (GET /api/me) -------------------------

_ME_MAX_BYTES = 10 * 1024 * 1024
_USERNAME_MAX = 100
_ID_MAX = 100
_FUTURE_SLACK_MS = 24 * 3600 * 1000


@dataclass(frozen=True)
class Finish:
    identity: str  # "<progress id>:<finishedAt ms>"
    library_item_id: str
    finished_ms: int
    day: str  # YYYY-MM-DD on the server's clock
    start: str | None  # a day, or None when startedAt cannot be trusted


@dataclass(frozen=True)
class FinishedListens:
    account_id: str
    username: str
    finishes: list  # newest first
    unusable: int  # finished books whose id or date could not be used


@dataclass(frozen=True)
class AbsFailure:
    kind: str  # "unreachable" | "refused" | "unexpected"


def _ms_day(value, *, limit_ms: int | None = None) -> str | None:
    """A Unix-ms int above zero as a local day, else None. A bool is not an int here."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    if limit_ms is not None and value > limit_ms:
        return None
    try:
        return datetime.fromtimestamp(value / 1000).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def _usable_id(value) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= _ID_MAX and value.isprintable()


def _is_finished_book(row: dict) -> bool:
    if row.get("isFinished") is not True or row.get("episodeId") is not None:
        return False
    return row.get("mediaItemType") in (None, "book")


def _read_finish(row: dict, now_ms: float) -> Finish | None:
    progress_id = row.get("id")
    item_id = row.get("libraryItemId")
    finished = row.get("finishedAt")
    if not (_usable_id(progress_id) and _usable_id(item_id)):
        return None
    day = _ms_day(finished, limit_ms=int(now_ms) + _FUTURE_SLACK_MS)
    if day is None:
        return None
    started = row.get("startedAt")
    start = _ms_day(started)
    if start is not None and started >= finished:
        start = None  # equal is a click on "Mark as finished"; later is a past-dated finish
    return Finish(f"{progress_id}:{finished}", item_id, finished, day, start)


async def finished_listens(url: str, token: str) -> FinishedListens | AbsFailure:
    """The finished books on one reader's own Audiobookshelf account.

    One GET /api/me, no redirect followed, so the key cannot leave for another
    host. The reply is untrusted: capped, then checked field by field. Nothing
    from it, the header or an exception's text is logged (httpcore puts an
    illegal header value, the key, into its message).
    """
    if sendable.problem(token):
        return AbsFailure("refused")
    target = f"{url.rstrip('/')}/api/me"
    try:
        async with httpx.AsyncClient(timeout=config.HTTP_TIMEOUT) as client:
            resp, body = await outbound.fetch_capped(
                client,
                target,
                max_bytes=_ME_MAX_BYTES,
                retries=0,
                follow_redirects=False,
                headers={"Authorization": f"Bearer {token}"},
            )
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        logger.warning("Audiobookshelf finished listens: %s", type(exc).__name__)
        return AbsFailure("unreachable")
    if resp.status_code in (401, 403):
        return AbsFailure("refused")
    if resp.status_code != 200 or not body:
        return AbsFailure("unexpected")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return AbsFailure("unexpected")
    if not isinstance(data, dict):
        return AbsFailure("unexpected")
    account_id = data.get("id")
    progress = data.get("mediaProgress")
    if not _usable_id(account_id) or not isinstance(progress, list):
        return AbsFailure("unexpected")
    username = data.get("username")
    # A lone surrogate is legal in JSON and cannot be sent to a browser.
    username = (username[:_USERNAME_MAX].encode("utf-8", "replace").decode()
                if isinstance(username, str) else "")

    now_ms = time.time() * 1000
    seen: dict[str, Finish] = {}
    unusable = 0
    for row in progress:
        if not isinstance(row, dict) or not _is_finished_book(row):
            continue
        finish = _read_finish(row, now_ms)
        if finish is None:
            unusable += 1
        else:
            seen.setdefault(finish.identity, finish)
    finishes = sorted(seen.values(), key=lambda f: (-f.finished_ms, f.identity))
    return FinishedListens(account_id, username, finishes, unusable)


def get_playback_url(abs_url: str, abs_id: str, public_url: str | None = None) -> str:
    """Construct the browser-facing Audiobookshelf item URL.

    ``abs_url`` stays the API/sync endpoint. ``public_url`` is the optional
    ``abs_public_url`` setting, for deployments where Shelf reaches
    Audiobookshelf over an internal Docker/LAN address while the user's browser
    reaches it through a reverse proxy. Blank falls back to ``abs_url``, which
    is the pre-existing behaviour. Both are read by the caller — this stays a
    pure string builder because one caller maps it over every linked item.
    """
    base_url = (public_url or abs_url).rstrip("/")
    return f"{base_url}/item/{abs_id}"


def _split_title(title: str) -> tuple[str, str]:
    """The title in one form, without a leading English article, as its main
    part and the subtitle part that follows (with its mark, or empty)."""
    import re
    import unicodedata
    # NFKC before the split, because it makes a full-width colon a subtitle colon.
    # It would turn a free-standing Japanese voicing mark into a space and a mark,
    # so that becomes the combining mark before it.
    title = (title or "").replace("\u309b", "\u3099").replace("\u309c", "\u309a")
    # It would also make "81/2" of "8½", so a fraction stands apart first.
    title = title_fractions.one_way(title_match.spaced_colon(title))
    title = unicodedata.normalize("NFKC", title).casefold().strip()
    title = re.sub(r"^(the|a|an)\s+", "", title)
    main = re.sub(r"\s*[:—–\-]\s.*$", "", title)
    return main, title[len(main):]


def _normalize_title(title: str) -> str:
    """The key a title is linked by: `title_match.title_key`, without a leading
    English article and without the subtitle.

    A title with no letter or digit has an empty key and never title-matches
    (see `auto_link`).
    """
    return title_match.title_key(_split_title(title)[0])


def _subtitle_key(title: str, subtitle: str | None) -> tuple[str, str]:
    """`title_match.subtitle_keys` of the part `_normalize_title` drops, and `subtitle`."""
    main, dropped = _split_title(title)
    return title_match.subtitle_keys(dropped, subtitle, main)


def _authors_compatible(a: str | None, b: str | None) -> bool:
    """Guard title-only matches: when both sides have authors, the first
    author of one must appear in the other's author string. Items without
    authors still match by title alone."""
    if not a or not b:
        return True
    first_a = a.split(",")[0].strip().casefold()
    first_b = b.split(",")[0].strip().casefold()
    return bool(first_a) and bool(first_b) and (first_a in b.casefold() or first_b in a.casefold())


def auto_link(origin_ids, file_subtitles: Mapping[int, str] | None = None) -> int:
    """Link each origin item to the same work in another format.

    A candidate is a live row that is not itself an origin and has a
    different ``media_type``. A shared ISBN matches first; otherwise
    normalized-title equality plus compatible authors, and then the numbers and
    the words after the main title must not name another book
    (`title_match.same_book`). Nor may another item of that title and author,
    whatever its type and other origins included, be a second book that the one
    that says less could be (`title_match.no_other_fits`): "Mistborn" is linked to
    neither of two volumes, and "The Lord of the Rings" to neither of two books.
    When the origin is the one that says more, the items that fit the other item's
    author are looked at too, because an item with no author fits books whose
    authors do not fit each other.
    `file_subtitles` maps an item id to the subtitle an imported file gave it.
    It stands in where the stored subtitle is blank, for the origin and for every
    other item of the title; it is used for this call only and never stored.
    Returns the number of links inserted. Opens its own connection, so call it
    only after the caller's write transaction has committed (G112).
    """
    import functools
    origin_set = {int(i) for i in origin_ids}
    file_subtitles = file_subtitles or {}
    if not origin_set:
        return 0
    inserted = 0
    # Every origin is compared with every item, so each title's keys are kept for this call.
    key_of = functools.cache(_normalize_title)
    subtitle_of = functools.cache(_subtitle_key)

    def keys_of(item) -> tuple[str, str]:
        stored = item["subtitle"]
        if not (stored or "").strip():
            stored = file_subtitles.get(item["id"])
        return subtitle_of(item["title"], stored)

    with get_db() as db:
        # Batched: an ABS library can hold more ids than SQLite binds at once.
        ordered = sorted(origin_set)
        origins = []
        for start in range(0, len(ordered), 500):
            batch = ordered[start:start + 500]
            origins += db.execute(
                "SELECT id, title, subtitle, authors, isbn, media_type FROM items_live "
                f"WHERE id IN ({','.join('?' * len(batch))})",
                batch,
            ).fetchall()

        for origin in origins:
            norm_title = key_of(origin["title"])

            # Match by ISBN, in whichever form either item stores it
            if origin["isbn"]:
                forms = isbn_holder.stored_forms(db, origin["isbn"])
                matches = db.execute(
                    f"SELECT id FROM items_live WHERE isbn IN ({', '.join('?' for _ in forms)}) "
                    "AND id != ? AND media_type != ?",
                    (*forms, origin["id"], origin["media_type"]),
                ).fetchall()
            else:
                matches = []

            # Match by normalized title + compatible authors if no ISBN match.
            # An empty normalized title (punctuation only) cannot tell: no match.
            if not matches and norm_title:
                all_items = db.execute(
                    "SELECT id, title, subtitle, authors, media_type FROM items_live WHERE id != ?",
                    (origin["id"],),
                ).fetchall()
                same_title = [i for i in all_items if key_of(i["title"]) == norm_title]
                ours = keys_of(origin)
                theirs = {i["id"]: keys_of(i) for i in same_title}

                def fitting(authors) -> list:
                    """The keys of the items that fit `authors`."""
                    return [theirs[i["id"]] for i in same_title
                            if _authors_compatible(authors, i["authors"])]

                by_our_author = fitting(origin["authors"])
                for i in same_title:
                    if (i["id"] in origin_set or i["media_type"] == origin["media_type"]
                            or not _authors_compatible(origin["authors"], i["authors"])):
                        continue
                    key = theirs[i["id"]]
                    if (title_match.same_book(ours, key) is False
                            or not title_match.no_other_fits(ours, key, by_our_author)):
                        continue
                    # An item with no author may fit books that do not fit ours.
                    if (title_match.says_more(ours, key)
                            and not title_match.no_other_fits(ours, key, fitting(i["authors"]))):
                        continue
                    matches.append(i)

            for match in matches:
                match_id = match["id"] if isinstance(match, dict) else match[0]
                a_id = min(origin["id"], match_id)
                b_id = max(origin["id"], match_id)
                try:
                    cur = db.execute(
                        "INSERT OR IGNORE INTO item_links (item_a_id, item_b_id) VALUES (?, ?)",
                        (a_id, b_id),
                    )
                    inserted += max(cur.rowcount, 0)
                except Exception:
                    pass
    return inserted


def _auto_link_items():
    """Create item_links between items that appear to be the same work in different formats.

    The origins are every live row with an ``abs_id``; the candidate set
    ("not an origin") is then exactly the old ``abs_id IS NULL``.
    """
    with get_db() as db:
        ids = [r[0] for r in db.execute("SELECT id FROM items_live WHERE abs_id IS NOT NULL").fetchall()]
    auto_link(ids)
