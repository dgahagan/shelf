"""Portable library archive — the reader: validates and opens an untrusted
archive file. It takes no database; `tests/test_archive_modules.py` pins that.
"""
import json
import logging
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from app import i18n
from app.row_ids import fits_sqlite_int
from app.services import archive_format, archive_values
from app.services.copy_departure_values import NOTE_MAX, DepartureRefused, parse_date, parse_note, parse_reason
from app.services.covers import MAX_COVER_SIZE, MIN_COVER_SIZE, _looks_like_image

# The reader keeps the logger name it had inside archive.py: app/log_handler.py
# stores record.name in log_entries, which the Logs page shows.
logger = logging.getLogger("app.services.archive")


#: Longest source-library label kept (app/routers/libraries.py MAX_NAME).
_LIBRARY_LABEL_MAX = 100


def library_label(manifest: dict) -> str | None:
    """The manifest's optional `library` name, as a display label, or None."""
    value = manifest.get("library")
    if not isinstance(value, str):
        return None
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return None
    value = value.strip()
    return value[:_LIBRARY_LABEL_MAX] if value else None


_DELETED_AT_SHAPE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

#: `_valid_deleted_at`'s answer for a record that is in Trash but whose own
#: deletion date cannot be kept: it is trashed as of the import.
DELETED_NOW = "now"


def _valid_deleted_at(value) -> str | None:
    """What an archive's `deleted_at` value means, checked before any write.

    - `None` — absent or null: the row is live. A v1 archive has no such key
      at all, so every one of its rows lands here (G87).
    - the value itself — `YYYY-MM-DD HH:MM:SS`, SQLite's `datetime('now')`
      shape, a real date, and not later than now (UTC, as SQLite stores it).
      The source's deletion date survives, so the Trash retention clock does
      not restart on a move to a new install.
    - `DELETED_NOW` — anything else. The archive is untrusted: a malformed or
      future value would otherwise set how long the row sits in Trash. The
      row still goes to Trash, as its source said, dated now; the caller
      reports it.
    """
    if value is None:
        return None
    if isinstance(value, str) and _DELETED_AT_SHAPE.match(value):
        try:
            stamp = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return DELETED_NOW
        if stamp <= datetime.now(timezone.utc).replace(tzinfo=None):
            return value
    return DELETED_NOW


def _valid_departure(entry: dict, trashed: bool) -> dict:
    """What a departed entry overrides, or `ValueError`. No date means the
    copy is here (G87). A later day than today is kept: the source server may
    be in another time zone. A copy that left has no shelf position."""
    on, reason, note = (entry.get(f"left_{key}") for key in ("on", "reason", "note"))
    if on is None and reason is None and note is None:
        return {}
    number = entry.get("copy_number")
    if on is None:
        raise ValueError(archive_values.copy_left_without_date(number))
    if trashed:
        raise ValueError(archive_values.copy_left_and_in_trash(number))
    try:
        return {"left_on": parse_date(on), "left_reason": parse_reason(reason),
                "left_note": parse_note(note), "position_order": None}
    except DepartureRefused as e:
        raise ValueError(
            archive_values.copy_note_too_long(number, NOTE_MAX) if e.code == "note" and isinstance(note, str)
            else archive_values.copy_refused(f"left_{'on' if e.code == 'date' else e.code}")) from None


def _validated_copies(item: dict) -> list[dict] | None:
    """Return the item's `copies` array, checked against every constraint the
    table carries, or raise `ValueError` naming the first violation.

    **`None` and `[]` are different answers.** `None` means the key was absent
    (or JSON null) — every archive taken before 0.38.0 — and the caller keeps
    the legacy one-copy-from-`location` behaviour. `[]` means the archive said,
    explicitly, that this item has no physical copies, which is a real state
    for a located wishlist item (G86) and must survive its own round trip.
    Collapsing the two is what B3 was.

    **Validation happens before a single row is written, and that is the
    point.** `apply_plan` catches a per-item exception into `errors` and then
    returns normally, so `get_db()` commits everything written before the
    raise. A violation discovered on the second of two copies would otherwise
    leave the item, its tags, its first copy and any location the item alone
    created committed, while the report tells the user that item failed. An
    archive is untrusted input; it must not be able to raise `IntegrityError`
    out of an import, and it must not be able to half-import an item either.

    The constraints, all from `SCHEMA` in app/database.py:
      - `UNIQUE(item_id, copy_number)` — integer, unique within the item
      - `CHECK(acquisition_price IS NULL OR acquisition_price >= 0)`
      - `CHECK(is_primary IN (0, 1))`
      - `copy_barcode UNIQUE` collection-wide — *not* checked here: a
        collision with a row this import did not write is salvageable by
        dropping the barcode, which the caller does, and reporting it.

    Type-checking the text columns is part of that same guarantee, not
    housekeeping. `location` reaches `.strip()` in the location resolver and
    `copy_barcode` reaches it here, both *after* the item and its primary copy
    are already written — so a `{"location": {}}` used to raise
    `AttributeError` out of the middle of an import and leave an item, a copy
    and a location committed while the report said nothing was imported. That
    is exactly what this branch's own G85 forbids. B4.

    Returns the entries sorted by `copy_number`. `is_primary` is normalised to
    the first copy only when the array does not already carry exactly one — an
    array with no primary, or with several, is repaired rather than refused,
    since the partial unique index `idx_item_copies_one_primary` would
    otherwise raise and a malformed flag is not worth losing an item over. A
    *valid* non-first primary is preserved as given: rewriting it moved the
    physical primary away from the location `items.location_id` still named,
    which is the reader disagreement #116 exists to remove. B2.
    """
    if "copies" not in item:
        return None
    raw = item["copies"]
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValueError(archive_values.field_refused("copies"))

    out: list[dict] = []
    seen: set[int] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError(archive_values.field_refused("copies"))
        number = entry.get("copy_number")
        if not _sqlite_int(number):
            raise ValueError(archive_values.copy_refused("copy_number"))
        if number in seen:
            raise ValueError(archive_values.copy_number_twice(number))
        seen.add(number)

        try:
            price = archive_values.number(entry.get("acquisition_price"), whole=False)
        except ValueError:
            raise ValueError(archive_values.copy_refused("acquisition_price")) from None
        if price is not None and price < 0:
            raise ValueError(archive_values.copy_price_negative())

        try:
            position = archive_values.number(entry.get("position_order"), whole=True)
        except ValueError:
            raise ValueError(archive_values.copy_refused("position_order")) from None

        for field in archive_format._COPY_TEXT_FIELDS:
            value = entry.get(field)
            if value is not None and not (isinstance(value, str) and archive_values.sendable(value)):
                raise ValueError(archive_values.copy_refused(field))

        copy = {field: entry.get(field) for field in archive_format._COPY_FIELDS}
        copy["copy_number"] = number
        copy["acquisition_price"] = price
        copy["position_order"] = position
        # Beside the _COPY_FIELDS values, never among them: the copy funnels
        # refuse the key by name. `_import_copies` replays it through
        # `trash_copy` after the row is written.
        copy["deleted_at"] = _valid_deleted_at(entry.get("deleted_at"))
        copy.update(_valid_departure(entry, copy["deleted_at"] is not None))
        # A trashed or departed copy is never primary — `trash_copy` and
        # `depart_copy` demote in the statement that stamps it — and an
        # archive cannot say otherwise.
        here = copy["deleted_at"] is None and copy["left_on"] is None
        copy["is_primary"] = 1 if entry.get("is_primary") and here else 0
        out.append(copy)

    out.sort(key=lambda c: c["copy_number"])
    # Repaired over the live copies only. An item whose copies are all in Trash
    # or gone has no primary, its source's own state after the last one went
    # (G86: a located item with no live copy is real).
    live = [c for c in out if c["deleted_at"] is None and c["left_on"] is None]
    if live and sum(c["is_primary"] for c in live) != 1:
        for index, copy in enumerate(live):
            copy["is_primary"] = 1 if index == 0 else 0
    return out


# SQLite's NOCASE folds only the 26 ASCII letters. Python's `lower()` and
# `casefold()` fold far more (`casefold("Straße") == "strasse"`), so they would
# call two names equal that the database keeps apart.
_ASCII_FOLD = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")

# An echoed archive name is capped so a hostile file cannot fill the refusal.
_ECHO_LIMIT = 80

# `json.loads` returns an int of any size, and `sqlite3` refuses one outside
# SQLite's INTEGER range with `OverflowError` at the write — from apply's
# top-level location pass, outside every per-record `try`, a 500 instead of a
# refusal. So the reader bounds what it accepts.
def _sqlite_int(value) -> bool:
    """True for an `int` (never a `bool`) that SQLite can store."""
    return type(value) is int and fits_sqlite_int(value)


def _echo(name: str) -> str:
    return name if len(name) <= _ECHO_LIMIT else name[:_ECHO_LIMIT] + "…"


def _location_refusal(message: str, name: str) -> "archive_format.ArchiveError":
    return archive_format.ArchiveError(message % {"name": _echo(name)})


def _validated_location_tree(locations: list) -> list[dict]:
    """Return the archive's `locations` entries ordered parents-first, each
    normalised to `{name, label, parent, sort_order}`, or raise `ArchiveError`.

    Pure: no database access, so the reader can run it before planning and a
    malformed tree is refused before anything is written (G85).

    **An entry with neither `label` nor `parent` is a legacy root** — every
    v1/v2 archive, or a hand-made file — named by its full `name`; it comes
    back with `label` and `parent` both `None` (G87: absent is its own answer,
    never `""`). The name is not split on `" / "`. An entry carrying **either**
    key must carry both, and is checked as a tree node:

      - `label` is a non-empty string; `parent` is `None` (a root) or a string;
      - `parent` names an entry in the list — by exact stripped `name` first,
        then by an ASCII case-insensitive match (SQLite `NOCASE`'s folding)
        only when exactly one entry matches. The returned `parent` is that
        entry's exact `name`;
      - the parent links form no cycle;
      - `name` is `parent + " / " + label` (or `label` for a root), as
        written, after `strip()` — item references use `name`, so this is
        what keeps them resolving to the node the tree builds.

    Duplicate names are refused only when **exactly** equal: an upgraded
    library can hold both `Office` and `office`, because the original
    `locations.name` key is BINARY. `sort_order`, when present and not null,
    must be an `int` (`bool` refused) inside SQLite's INTEGER range; absent
    or null is 0.
    """
    entries: list[dict] = []
    for raw in locations:
        if not isinstance(raw, dict):
            raise archive_format.ArchiveError(i18n.gettext(
                "library.json inside the archive has the wrong shape "
                "(a location is not an object)."))
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            raise archive_format.ArchiveError(i18n.gettext(
                "library.json inside the archive has the wrong shape "
                "(a location has no name)."))
        name = name.strip()

        sort_order = raw.get("sort_order")
        if sort_order is None:
            sort_order = 0
        elif type(sort_order) is not int:
            raise _location_refusal(i18n.gettext(
                "The archive's location \"%(name)s\" has a sort order that "
                "is not a whole number."), name)
        elif not _sqlite_int(sort_order):
            raise _location_refusal(i18n.gettext(
                "The archive's location \"%(name)s\" has a sort order that "
                "is out of range."), name)

        has_label, has_parent = "label" in raw, "parent" in raw
        if not has_label and not has_parent:
            entries.append({"name": name, "label": None, "parent": None,
                            "sort_order": sort_order})
            continue
        if has_label != has_parent:
            raise _location_refusal(i18n.gettext(
                "The archive's location \"%(name)s\" carries only one of "
                "label and parent."), name)
        label, parent = raw["label"], raw["parent"]
        if not isinstance(label, str) or not label.strip():
            raise _location_refusal(i18n.gettext(
                "The archive's location \"%(name)s\" has no label."), name)
        if parent is not None and not isinstance(parent, str):
            raise _location_refusal(i18n.gettext(
                "The archive's location \"%(name)s\" has a parent that is "
                "not a name."), name)
        entries.append({"name": name, "label": label.strip(),
                        "parent": parent.strip() if parent is not None else None,
                        "sort_order": sort_order, "tree": True})

    by_name: dict[str, int] = {}
    by_fold: dict[str, list[int]] = {}
    for index, entry in enumerate(entries):
        if entry["name"] in by_name:
            raise _location_refusal(i18n.gettext(
                "The archive lists the location \"%(name)s\" twice."), entry["name"])
        by_name[entry["name"]] = index
        by_fold.setdefault(entry["name"].translate(_ASCII_FOLD), []).append(index)

    # Resolve each tree node's parent to an entry index.
    parent_of: dict[int, int] = {}
    for index, entry in enumerate(entries):
        if not entry.get("tree") or entry["parent"] is None:
            continue
        written = entry["parent"]
        target = by_name.get(written)
        if target is None:
            folded = by_fold.get(written.translate(_ASCII_FOLD), [])
            if len(folded) != 1:
                raise _location_refusal(i18n.gettext(
                    "The archive's location \"%(name)s\" names a parent the "
                    "archive does not list."), entry["name"])
            target = folded[0]
        parent_of[index] = target

    # Cycles first: a cycle cannot also satisfy the name rule below (each name
    # is strictly longer than its parent's), so checking names first would
    # leave this branch unreachable and report the wrong reason.
    depth: dict[int, int] = {}
    for start in range(len(entries)):
        chain: list[int] = []
        on_chain: set[int] = set()
        node = start
        while node not in depth and node in parent_of:
            if node in on_chain:
                raise _location_refusal(i18n.gettext(
                    "The archive's location \"%(name)s\" is its own ancestor."),
                    entries[node]["name"])
            on_chain.add(node)
            chain.append(node)
            node = parent_of[node]
        base = depth.get(node, 0)
        depth.setdefault(node, base)
        for offset, member in enumerate(reversed(chain), start=1):
            depth[member] = base + offset

    for entry in entries:
        if not entry.pop("tree", False):
            continue
        expected = (entry["label"] if entry["parent"] is None
                    else entry["parent"] + " / " + entry["label"])
        if entry["name"] != expected:
            raise _location_refusal(i18n.gettext(
                "The archive's location \"%(name)s\" does not match its "
                "parent and label."), entry["name"])

    for index, target in parent_of.items():
        entries[index]["parent"] = entries[target]["name"]

    order = sorted(range(len(entries)), key=lambda i: (depth[i], i))
    return [entries[i] for i in order]


def _validated_platforms(platforms) -> list[dict] | None:
    """Return the archive's top-level `game_platforms` list, each entry
    normalised to `{slug, name, sort_order}`, or raise `ArchiveError`.

    `None` when the key is absent or JSON null — a v1/v2 archive — and `[]`
    when the archive said, explicitly, that its items reference no platform
    (G87). The key is deliberately kept out of `_LIBRARY_KEYS`, whose coercion
    turns absent into `[]` and would erase that difference; so this function
    owns the outer type check too. Pure, like `_validated_location_tree`.
    """
    if platforms is None:
        return None
    if not isinstance(platforms, list):
        raise archive_format.ArchiveError(i18n.gettext(
            "library.json inside the archive has the wrong shape "
            "(game_platforms is not a list)."))
    out: list[dict] = []
    seen: set[str] = set()
    for raw in platforms:
        if not isinstance(raw, dict):
            raise archive_format.ArchiveError(i18n.gettext(
                "library.json inside the archive has the wrong shape "
                "(a game platform is not an object)."))
        slug, name = raw.get("slug"), raw.get("name")
        if not isinstance(slug, str) or not slug.strip():
            raise archive_format.ArchiveError(i18n.gettext(
                "library.json inside the archive has the wrong shape "
                "(a game platform has no slug)."))
        slug = slug.strip()
        if not isinstance(name, str) or not name.strip():
            raise archive_format.ArchiveError(i18n.gettext(
                "The archive's game platform \"%(slug)s\" has no name.")
                % {"slug": _echo(slug)})
        sort_order = raw.get("sort_order")
        if sort_order is None:
            sort_order = 0
        elif type(sort_order) is not int:
            raise archive_format.ArchiveError(i18n.gettext(
                "The archive's game platform \"%(slug)s\" has a sort order "
                "that is not a whole number.") % {"slug": _echo(slug)})
        elif not _sqlite_int(sort_order):
            raise archive_format.ArchiveError(i18n.gettext(
                "The archive's game platform \"%(slug)s\" has a sort order "
                "that is out of range.") % {"slug": _echo(slug)})
        if slug in seen:
            raise archive_format.ArchiveError(i18n.gettext(
                "The archive lists the game platform \"%(slug)s\" twice.")
                % {"slug": _echo(slug)})
        seen.add(slug)
        out.append({"slug": slug, "name": name.strip(), "sort_order": sort_order})
    return out


# ---------------------------------------------------------------------------
# Reading an archive — the security rail
# ---------------------------------------------------------------------------
#
# An uploaded archive is untrusted input even though only admins can post one:
# an admin can be handed a zip by someone else. Every guard below assumes the
# file is hostile.

MAX_ENTRIES = 50_000                     # entry-count bomb
MAX_JSON_SIZE = 100 * 1024 * 1024        # library.json / manifest.json
MAX_TOTAL_UNCOMPRESSED = 2 * 1024 * 1024 * 1024   # everything we ever read
MAX_UPLOAD_SIZE = 500 * 1024 * 1024      # compressed upload (DB-restore parity)

_COVER_PREFIX = "covers/"
# Flat cover names only: no directories, no leading dot, no traversal.
_COVER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_READ_CHUNK = 256 * 1024

def _reject_entry_name(name: str) -> str | None:
    """Return a reason the entry name is unacceptable, or None if it's fine.

    The layout is a closed set — `manifest.json`, `library.json`, and flat
    `covers/<name>` — so this is an allowlist, not a blocklist of tricks.
    Everything a zip-slip needs (`..`, absolute paths, drive letters,
    backslash separators, nested directories) fails the allowlist by
    construction rather than by enumeration.
    """
    if not name or "\x00" in name or "\\" in name:
        return "unexpected entry name"
    if name in ("manifest.json", "library.json"):
        return None
    if not name.startswith(_COVER_PREFIX):
        return "unexpected entry"
    leaf = name[len(_COVER_PREFIX):]
    if not _COVER_NAME_RE.match(leaf):
        return "unexpected cover entry"
    return None


class ArchiveReader:
    """Validated, bounded access to an uploaded archive.

    Use as a context manager. Construction validates the zip container, the
    entry layout, and the manifest; `library` is parsed on first access under
    a size cap; cover bytes come only through `read_cover`, which applies the
    same image validation the upload path uses. Callers cannot reach the raw
    zip, so they cannot skip a check.
    """

    def __init__(self, path: Path):
        self._path = Path(path)
        self._budget = MAX_TOTAL_UNCOMPRESSED
        self._library: dict | None = None

        try:
            size = self._path.stat().st_size
        except OSError:
            raise archive_format.ArchiveError(i18n.gettext("The uploaded file could not be read."))
        if size > MAX_UPLOAD_SIZE:
            raise archive_format.ArchiveError(i18n.gettext("Archive is too large (max 500 MB)."))

        try:
            self._zf = zipfile.ZipFile(self._path)
        except (zipfile.BadZipFile, OSError):
            raise archive_format.ArchiveError(i18n.gettext("That file is not a zip archive."))

        try:
            self._validate_layout()
            self.manifest = self._load_manifest()
        except Exception:
            self._zf.close()
            raise

    # -- lifecycle ---------------------------------------------------------

    def __enter__(self) -> "ArchiveReader":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._zf.close()

    # -- validation --------------------------------------------------------

    def _validate_layout(self) -> None:
        infos = self._zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise archive_format.ArchiveError(
                i18n.gettext("Archive has too many entries (max %(max)s).")
                % {"max": f"{MAX_ENTRIES:,}"}
            )

        declared_total = 0
        seen: set[str] = set()
        self._covers: dict[str, zipfile.ZipInfo] = {}
        self._entries: dict[str, zipfile.ZipInfo] = {}

        for info in infos:
            name = info.filename
            reason = _reject_entry_name(name)
            if reason:
                raise archive_format.ArchiveError(i18n.gettext("Archive contains an %(reason)s — refusing to read it.") % {"reason": reason})
            if info.is_dir():
                raise archive_format.ArchiveError(i18n.gettext("Archive contains a directory entry — refusing to read it."))
            # Unix mode is in the high 16 bits of external_attr; a symlink
            # would let an extracted cover point anywhere on the host.
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise archive_format.ArchiveError(i18n.gettext("Archive contains a symlink — refusing to read it."))
            if name in seen:
                raise archive_format.ArchiveError(i18n.gettext("Archive contains duplicate entries — refusing to read it."))
            seen.add(name)

            # Header sizes are attacker-controlled, so this is only a cheap
            # early-out; the real limits are enforced on actual reads below.
            declared_total += info.file_size
            if declared_total > MAX_TOTAL_UNCOMPRESSED:
                raise archive_format.ArchiveError(i18n.gettext("Archive is too large when uncompressed."))

            self._entries[name] = info
            if name.startswith(_COVER_PREFIX):
                self._covers[name] = info

        for required in ("manifest.json", "library.json"):
            if required not in self._entries:
                raise archive_format.ArchiveError(
                    i18n.gettext("That zip is not a Shelf archive (no {} inside).").format(required)
                )

    def _load_manifest(self) -> dict:
        manifest = self._read_json("manifest.json")
        if manifest.get("format") != archive_format.FORMAT_NAME:
            raise archive_format.ArchiveError(i18n.gettext("That zip is not a Shelf portable archive."))
        version = manifest.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise archive_format.ArchiveError(i18n.gettext("Archive has an unrecognized format version."))
        if version > archive_format.FORMAT_VERSION:
            raise archive_format.ArchiveError(
                i18n.gettext(
                    "This archive was made by a newer version of Shelf "
                    "(format version %(version)s; this instance reads version "
                    "%(current)s). Upgrade Shelf, then import it again."
                ) % {"version": version, "current": archive_format.FORMAT_VERSION}
            )
        return manifest

    # -- bounded reads -----------------------------------------------------

    def _spend(self, n: int) -> None:
        """Cumulative backstop behind the declared-size check: it only bites if
        a central-directory header ever understates an entry's real size."""
        self._budget -= n
        if self._budget < 0:
            raise archive_format.ArchiveError(i18n.gettext("Archive is too large when uncompressed."))

    def _read_bounded(self, info: zipfile.ZipInfo, limit: int, what: str) -> bytes:
        """Read at most `limit` bytes of actual decompressed data, then fail.

        Deliberately does not consult `info.file_size`: a zip bomb declares a
        small size and expands to gigabytes, so the limit has to bite on the
        bytes we actually pull out of the decompressor.
        """
        chunks: list[bytes] = []
        remaining = limit
        try:
            with self._zf.open(info) as fh:
                while True:
                    chunk = fh.read(min(_READ_CHUNK, remaining + 1))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise archive_format.ArchiveError(i18n.gettext("%(what)s is too large — refusing to read it.") % {"what": what})
                    self._spend(len(chunk))
                    chunks.append(chunk)
        except archive_format.ArchiveError:
            raise
        except (zipfile.BadZipFile, OSError, EOFError, RuntimeError):
            raise archive_format.ArchiveError(i18n.gettext("%(what)s could not be read — the archive is damaged.") % {"what": what})
        return b"".join(chunks)

    def _read_json(self, name: str) -> dict:
        raw = self._read_bounded(self._entries[name], MAX_JSON_SIZE, name)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):  # nested too deep
            raise archive_format.ArchiveError(i18n.gettext("%(name)s inside the archive is not valid JSON.") % {"name": name})
        if not isinstance(parsed, dict):
            raise archive_format.ArchiveError(i18n.gettext("%(name)s inside the archive has the wrong shape.") % {"name": name})
        return parsed

    # -- payload accessors -------------------------------------------------

    @property
    def library(self) -> dict:
        """The parsed `library.json`, with every known top-level key coerced
        to a list so callers can iterate without re-checking types. Unknown
        keys are left alone — they are how a future version adds tables
        without a format bump."""
        if self._library is None:
            data = self._read_json("library.json")
            for key in archive_format._LIBRARY_KEYS:
                value = data.get(key)
                if value is None:
                    data[key] = []
                elif not isinstance(value, list):
                    raise archive_format.ArchiveError(
                        i18n.gettext(
                            "library.json inside the archive has the wrong shape "
                            "(%(key)s is not a list)."
                        ) % {"key": key}
                    )
            # Every entry is an object, and a named entry's name is text or
            # absent (G87: `None` is absent). Before the tree validator, so a
            # non-object `locations` entry gets this message.
            for key in archive_format._LIBRARY_KEYS:
                for n, entry in enumerate(data[key], start=1):
                    if not isinstance(entry, dict):
                        raise archive_format.ArchiveError(
                            i18n.gettext(
                                "library.json inside the archive has the wrong shape "
                                "(entry %(n)s of %(key)s is not an object)."
                            ) % {"n": n, "key": key}
                        )
                    if (key in ("tags", "borrowers", "series")
                            and entry.get("name") is not None
                            and not isinstance(entry["name"], str)):
                        raise archive_format.ArchiveError(
                            i18n.gettext(
                                "library.json inside the archive has the wrong shape "
                                "(the name of entry %(n)s of %(key)s is not text)."
                            ) % {"n": n, "key": key}
                        )
            unsendable = archive_values.library_refused(data)
            if unsendable:
                raise archive_format.ArchiveError(unsendable)
            # After the coercion above, so `locations` is a list here. The
            # tree comes back parents-first; `game_platforms` stays absent
            # (None) when the file has none (G87).
            data["locations"] = _validated_location_tree(data["locations"])
            data["game_platforms"] = _validated_platforms(data.get("game_platforms"))
            self._library = data
        return self._library

    @property
    def cover_names(self) -> set[str]:
        return set(self._covers)

    def read_cover(self, name: str) -> bytes | None:
        """Validated bytes for a `covers/...` entry, or None when the entry is
        absent or isn't a plausible image. Returns None rather than raising so
        one bad cover doesn't abort an otherwise good import; the importer
        counts the miss. Size and magic-byte rules are `covers.py`'s, the same
        ones the manual-upload path applies."""
        info = self._covers.get(name)
        if info is None:
            return None
        try:
            data = self._read_bounded(info, MAX_COVER_SIZE, "A cover image")
        except archive_format.ArchiveError:
            # DEBUG, not WARNING: this runs inside the import's write
            # transaction, and the INFO+ SQLiteHandler would block on it (G3).
            logger.debug("archive: cover entry %s exceeded its size limit", name)
            return None
        if len(data) < MIN_COVER_SIZE or not _looks_like_image(data):
            logger.debug("archive: cover entry %s is not a valid image", name)
            return None
        return data


def read_archive(path: Path) -> ArchiveReader:
    """Open an uploaded archive for reading. Raises ArchiveError with a
    user-facing message when the file isn't a readable Shelf archive."""
    return ArchiveReader(path)




MAX_IMPORT_UPLOAD_SIZE = MAX_UPLOAD_SIZE  # 500 MB, DB-restore parity (settings.py)
