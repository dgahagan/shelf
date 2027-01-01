"""The one place that inserts a row into `items`, and the one place that
updates user-supplied fields on one.

`INSERT INTO items` used to exist at 13 sites — `_save_item`, manual add, the
scan path, CSV import, photo-intake confirm, Hardcover sync and discover, ABS
sync, the store's bare-wishlist fallback, the game/DVD/book adds, and archive
import. G25 recorded the consequence: adding a metadata column meant auditing
all 13 and deciding capture-or-gap at each, and a plan that assumed
"everything funnels through `_save_item`" silently stored NULL for the new
`language` column on the headline photo-intake path.

`insert_item()` is that funnel. Adding a column to `items` now means adding it
to `SCHEMA` and `MIGRATIONS` (still both — see G1) and passing it wherever it
is actually known; no site can silently drop it, because an unknown field name
raises instead of being ignored.

**The value stage** (issue #54). Field *names* were the first invariant;
values are the second. `validate_item_fields()` enforces, once, every value
rule an item row carries — the ISBN check digit and the canonical 13/10 pair,
`media_type` membership, location existence, game-platform membership, the
disc format, the digitization state and note, the reading-status domain, the
`owned` flag — and raises a typed `ItemValueError` subclass when one fails.
`insert_item()` runs it before building the statement, and so do the two
update funnels:

- `update_item_fields(db, item_id, fields)` — one row, always stamps
  `updated_at`; with empty `fields` it is a bare touch.
- `update_items_fields(db, item_ids, fields)` — the bulk form, one statement.

Every route that writes a user-supplied value goes through one of the three
and reduces to `except ItemValueError as e`, rendering the message on its own
surface. Only system-managed columns (`cover_path`, `estimated_value`, the
synopsis backfill, the `location_id = NULL` cascades, name-keyed series
writes) still use a raw `UPDATE items SET`; `tests/test_item_write.py` allowlists
those and fails on any other.

`items.location_id` is also the compatibility seam for first-class physical
copies (#97). When a normal item write supplies that field, the write funnel
mirrors it into the item's primary copy after the item statement succeeds.
A location creates the first copy of an owned item only, and an update that
turns an unowned item owned creates it at the shelf the item already has
(`_copy_what_became_owned`). A null location never invents a copy, and
secondary copies are never moved by the legacy field. This keeps every
existing add/edit/import surface working while copy-specific UI can be
introduced separately.

**The virtual `wishlisted` field** (issue #125). Wishlist membership is not a
column on `items` — it is a row in `list_items`, and `app/services/lists.py`
is the only module that writes that table. All three funnels accept
`wishlisted: bool` anyway, popped before the name check so it never reaches
the statement, and applied through `lists.set_membership` on the same
connection inside the caller's transaction. One rule lives here and survives
the follow-on plan: **writing `owned = 1` removes wishlist membership** — you
do not wish for what you have — which is what makes Shelf Fill's promotion
correct without it knowing the list exists.

The single contradiction the funnel refuses is an *owned* item on the
wishlist, and it is refused **before anything is written** (G85): an archive
import catches per-item exceptions and carries on, so a raise after the
insert would leave a half-written record behind. Ownership is judged
effective rather than submitted — the `SCHEMA` default on insert, the row's
current value on a partial update — so `wishlisted=True` with no `owned` key
is a refusal, not a silent contradiction. `owned = 0` *without* `wishlisted`
writes no membership at all: a writer that forgets the field is a bug the
per-writer pins catch, not something this funnel papers over.

**Personal state** (Households 2b). `reading_status`, `date_started`,
`date_finished`, `hardcover_user_book_id` and `rating` belong to each reader, not to
the item (`household.PERSONAL_ITEM_COLUMNS`). All three funnels still accept
them, validate them with the rest, then take them out of the `items`
statement and upsert them into `user_item_state` for the connection's scope
user. A personal value with no user in scope raises
`household.UserScopeMissing` before anything is written, and a scope user
whose account has been deleted since the request authenticated raises
`live_user.UserGone`, also before anything is written (`_personal_user`).
`get_db()` rolls back what the connection wrote before the call. The physical
columns on `items` are frozen: nothing here writes them, and `items_live`
reads the scope user's row in their place.

**Reads** (reading life, part 3a). A write that names a reading status or
date also reconciles the user's reads in `user_reads`, through
`reading.reconcile`, on the same connection (`_write_personal`). Every
status writer records a read that way, at no call site of its own.

A field that is not present is not validated: an update that touches only
`notes` never reads `isbn`. Callers that hold a *provider's* value (an
Audiobookshelf ASIN, a Hardcover edition ISBN) pre-clean it with
`isbn.canonical_isbn_pair()` and pass `None` on failure — the funnel is strict
in both cases; dropping versus refusing is the caller's decision.

**Call these inside an existing `with get_db() as db:` block**, never around
one. The caller owns the transaction: several sites need the insert and their
follow-up writes (tags, scan log, cover path) to commit together, and
`cursor.lastrowid` is only meaningful on the connection that did the insert
(G16, G18).
"""

import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterable, Mapping

from app import household, i18n, live_user
# READING_STATUSES (the reading-status domain, in display order —
# `StatusLabels.options()` follows it) is declared in `app.config`, beside its
# words, because `app.config` cannot import this module. The funnel validates
# against it, and callers may still import it from here.
from app.config import (
    MEDIA_TYPES,
    READING_STATUSES,
    STATUS_MEDIA_TYPES,
    canonical_media_type,
)
from app.database import get_game_platforms
from app.services import author_index
from app.services import borrow_requests
from app.services import borrowings
from app.services import digitization
from app.services import disc_format
from app.services import fill_sessions
from app.services import isbn as isbn_svc
from app.services import item_copies
from app.services import lists
from app.services import publish_year
from app.services import puzzles
from app.services import rating as rating_svc
from app.services import reading
from app.services import series_defaults
from app.services import tags
from app.services import trash
from app.services import up_next
from app.services.write_targets import (  # noqa: F401 — re-exported
    IdentifierInTrash,
    ItemValueError,
    UnknownLocationError,
    validated_location_id,
)


#: The visibility states a caller may write (row 14d). The column's CHECK also
#: allows `public`, which is refused here until item 15 gives it a meaning.
#: No caller may write NULL or '' either: the column is NOT NULL (G89).
VISIBILITIES = ("household", "private")


class InvalidIsbn(ItemValueError):
    code = "invalid_isbn"
    field = "isbn"


class UnknownMediaType(ItemValueError):
    code = "unknown_media_type"
    field = "media_type"


class UnknownPlatform(ItemValueError):
    code = "unknown_platform"
    field = "platform"


class InvalidDiscFormat(ItemValueError):
    code = "invalid_disc_format"
    field = "disc_format"


class InvalidPieceCount(ItemValueError):
    code = "invalid_piece_count"
    field = "piece_count"


class InvalidDigitization(ItemValueError):
    code = "invalid_digitization"
    field = "digitization"


class DigitizationNoteTooLong(ItemValueError):
    code = "digitization_note_too_long"
    field = "digitization_note"


class InvalidReadingStatus(ItemValueError):
    code = "invalid_reading_status"
    field = "reading_status"


# Defined in `rating` (which this module imports) to avoid an import cycle;
# re-exported here beside its sibling.
InvalidRating = rating_svc.InvalidRating


class InvalidVisibility(ItemValueError):
    code = "invalid_visibility"
    field = "visibility"


class InvalidOwned(ItemValueError):
    code = "invalid_owned"
    field = "owned"


class InvalidWishlisted(ItemValueError):
    code = "invalid_wishlisted"
    field = "wishlisted"


#: Columns a caller may never set on insert — the database owns them.
#: `deleted_at` is owned by `trash_item` / `restore_item` below and by nothing
#: else. Both funnels build their `SET` clause from caller-supplied field
#: names, so refusing the name here is what makes "exactly four writers" true
#: of behaviour rather than only of the spelling a source pin can grep for:
#: without it, `update_item_fields(db, id, {"deleted_at": ...})` would reach
#: the column through the ordinary update path. `household_id` is owned the
#: same way. `visibility` is managed on insert only: a new item is always
#: `household`, so scan, import and sync never choose it. An update may set it
#: to one of `VISIBILITIES` (row 14d).
_MANAGED = frozenset({"id", "deleted_at", "household_id", "visibility"})
#: On update, `created_at` joins the list: it is set once, by SQLite.
#: `visibility` leaves it: the update funnel is how an item becomes private.
_MANAGED_ON_UPDATE = frozenset({"id", "created_at", "deleted_at", "household_id"})

# Cached column set for the `items` table. Read from the live schema rather
# than hardcoded, so this cannot drift from SCHEMA/MIGRATIONS the way a
# transcribed list would — which is the whole point of the module.
_columns: frozenset[str] | None = None


def item_columns(db) -> frozenset[str]:
    """Every column on `items`, cached after the first read."""
    global _columns
    if _columns is None:
        _columns = _read_columns(db)
    return _columns


def _read_columns(db) -> frozenset[str]:
    rows = db.execute("PRAGMA table_info(items)").fetchall()
    if not rows:
        raise RuntimeError(
            "PRAGMA table_info(items) returned no rows — the items table does "
            "not exist on this connection. insert_item() must be called on an "
            "initialised database."
        )
    # sqlite3.Row indexes by name; a bare tuple has the name at position 1.
    return frozenset(r["name"] if hasattr(r, "keys") else r[1] for r in rows)


def reset_column_cache() -> None:
    """Drop the cached column set. For tests that build a schema by hand."""
    global _columns
    _columns = None


def _validated_names(db, values: Mapping[str, Any], managed: frozenset[str],
                     who: str) -> None:
    """Refuse an unknown or database-managed field name, loudly."""
    columns = item_columns(db)
    unknown = set(values) - columns
    if unknown:
        # A stale cache is the benign explanation (a migration added a column
        # after the first insert of this process), so re-read once before
        # blaming the caller.
        columns = _read_columns(db)
        globals()["_columns"] = columns
        unknown = set(values) - columns
    if unknown:
        raise ValueError(
            f"{who}() got field(s) not on the items table: "
            f"{sorted(unknown)}. Add the column to both SCHEMA and MIGRATIONS "
            "in app/database.py (G1), or fix the spelling."
        )

    hit = set(values) & managed
    if hit:
        raise ValueError(
            f"{who}() cannot set {sorted(hit)} — the database assigns it."
        )


def validate_item_fields(db, fields: Mapping[str, Any]) -> dict[str, Any]:
    """Apply every value invariant to the fields present; return a new dict.

    Pure with respect to the connection except for the two existence lookups
    (locations, game_platforms). Never mutates its argument. Fields that are
    not present are not validated — an update touching only `notes` never
    reads `isbn`.

    Raises the matching `ItemValueError` subclass: `InvalidIsbn`,
    `UnknownMediaType`, `UnknownLocationError`, `UnknownPlatform`,
    `InvalidDiscFormat`, `InvalidPieceCount`, `InvalidDigitization`,
    `DigitizationNoteTooLong`, `InvalidReadingStatus`, `InvalidRating`, `InvalidOwned`,
    `InvalidVisibility`.
    """
    out: dict[str, Any] = dict(fields)

    # ISBN — the canonical pair rewrites BOTH columns whenever either is
    # supplied, so an inconsistent isbn10 a caller passed is overwritten and
    # a 979 gives isbn10 = None. `""` clears; explicit None clears both.
    if "isbn" in out or "isbn10" in out:
        raw = out.get("isbn")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raw = None if "isbn" in out else out.get("isbn10")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            out["isbn"] = None
            out["isbn10"] = None
        else:
            pair = isbn_svc.canonical_isbn_pair(str(raw))
            if pair is None:
                raise InvalidIsbn(i18n.gettext("Invalid ISBN: %(value)s") % {"value": raw}, value=raw)
            out["isbn"], out["isbn10"] = pair

    # A blank cover path is no cover. Keep the key present: a present None
    # clears, a dropped key would make the write a no-op (G87).
    if isinstance(out.get("cover_path"), str) and not out["cover_path"].strip():
        out["cover_path"] = None

    if "media_type" in out:
        # The backstop for every write path — insert, update and bulk update
        # alike. Routes canonicalise earlier, above their own duplicate
        # guards, because a guard that compares the raw value would miss a
        # twin stored under the canonical one; this is what guarantees
        # nothing retired can ever reach the table.
        mt = canonical_media_type(out["media_type"])
        out["media_type"] = mt
        if mt not in MEDIA_TYPES:
            raise UnknownMediaType(i18n.gettext("Unknown media type: %(value)r") % {"value": mt}, value=mt)

    if "location_id" in out:
        loc = out["location_id"]
        if isinstance(loc, str):
            loc = loc.strip()
            if not loc:
                loc = None
            else:
                try:
                    loc = int(loc)
                except ValueError:
                    raise UnknownLocationError(
                        i18n.gettext("Location %(value)s not found") % {"value": repr(loc)}, value=loc
                    ) from None
        out["location_id"] = validated_location_id(db, loc)

    # A full date is stored as its year: an archive exported before Shelf did so
    # still holds dates. Other text passes as it is, because refusing it would
    # fail archive records that import.
    if isinstance(out.get("publish_year"), str):
        year = publish_year.leading_year(out["publish_year"])
        if year is not None:
            out["publish_year"] = year

    if "platform" in out:
        plat = out["platform"]
        if isinstance(plat, str):
            plat = plat.strip() or None
        if plat is not None and plat not in get_game_platforms(db):
            raise UnknownPlatform(i18n.gettext("Unknown game platform: %(value)r") % {"value": plat}, value=plat)
        out["platform"] = plat

    if "disc_format" in out:
        # Checked whatever the media type: the value stays on an item whose
        # type changes, so changing the type back finds it again.
        raw = out["disc_format"]
        try:
            out["disc_format"] = disc_format.parse(raw)
        except ValueError:
            raise InvalidDiscFormat(
                i18n.gettext("Unknown disc format: %(value)r") % {"value": raw}, value=raw) from None

    if "piece_count" in out:
        raw = out["piece_count"]
        try:
            out["piece_count"] = puzzles.parse_pieces(raw)
        except ValueError:
            raise InvalidPieceCount(
                i18n.gettext("A piece count is a whole number from 1 to 100,000, not %(value)r")
                % {"value": raw}, value=raw) from None

    # Checked whatever the media type or ownership, as the disc format is: both
    # values stay on an item that is sold or changes type.
    if "digitization" in out:
        raw = out["digitization"]
        try:
            out["digitization"] = digitization.parse_state(raw)
        except ValueError:
            raise InvalidDigitization(
                i18n.gettext("Unknown digitization state: %(value)r") % {"value": raw}, value=raw) from None

    if "digitization_note" in out:
        raw = out["digitization_note"]
        try:
            out["digitization_note"] = digitization.parse_note(raw)
        except ValueError as e:
            raise DigitizationNoteTooLong(str(e), value=raw) from None

    if "reading_status" in out:
        status = out["reading_status"]
        if isinstance(status, str):
            status = status.strip() or None
        if status is not None and status not in READING_STATUSES:
            raise InvalidReadingStatus(
                i18n.gettext("Invalid reading status: %(value)r") % {"value": status}, value=status
            )
        out["reading_status"] = status

    if "rating" in out:
        out["rating"] = rating_svc.validate(out["rating"])

    if "owned" in out:
        out["owned"] = _coerce_owned(out["owned"])

    if "visibility" in out:
        # Exact match: no strip, no case fold, no None. A present key with no
        # usable value is a refusal, never "leave it" or "the default" —
        # the column is NOT NULL, and an absent key is how a caller leaves it.
        vis = out["visibility"]
        if not isinstance(vis, str) or vis not in VISIBILITIES:
            raise InvalidVisibility(
                i18n.gettext("Invalid visibility: %(value)r") % {"value": vis}, value=vis
            )

    return out


def _coerce_owned(value: Any) -> int:
    """`owned` as 0 or 1, or raise `InvalidOwned`.

    Factored out of `validate_item_fields` because two other callers need the
    *same* acceptance before validation has run: `_refuse_owned_wishlist`
    below, and `_apply_membership`'s promotion arm. Both see the caller's raw
    mapping — `validate_item_fields` normalises a copy — so a bare
    `values.get("owned") == 1` there would miss the `"1"` this funnel
    deliberately accepts, and silently leave a promoted item on the wishlist.
    """
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, str) and value.strip() in ("0", "1"):
        return int(value.strip())
    if isinstance(value, int) and value in (0, 1):
        return value
    raise InvalidOwned(i18n.gettext("Owned must be 0 or 1"), value=value)


def _pop_wishlisted(values: dict[str, Any]) -> bool | None:
    """Remove the virtual `wishlisted` key and return it as a bool, or None.

    `wishlisted` is not a column on `items` — it is membership of the wishlist
    in `list_items`. Popping it here is what keeps `_validated_names` from
    rejecting it as "not on the items table" and keeps it out of the SQL
    statement, exactly as `_execute_update` already pops `updated_at`.
    """
    if "wishlisted" not in values:
        return None
    value = values.pop("wishlisted")
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise InvalidWishlisted(i18n.gettext("Wishlisted must be true or false"), value=value)


def _pop_personal(values: dict[str, Any]) -> dict[str, Any]:
    """Remove the personal fields present in `values` and return them.

    `household.PERSONAL_ITEM_COLUMNS` are still physical columns on `items`,
    frozen since Households 2b, so `_validated_names` accepts them; this is
    what keeps them out of every `items` statement. They belong to the
    connection's scope user and land in `user_item_state` instead
    (`_write_personal`). Modelled on `_pop_wishlisted`.
    """
    return {name: values.pop(name) for name in household.PERSONAL_ITEM_COLUMNS
            if name in values}


def _personal_user(db, personal: Mapping[str, Any], *, check_live: bool = True) -> int | None:
    """The user a personal write lands on, or `UserScopeMissing`, or `UserGone`.

    Called before the funnel's first write (G85), so a refusal leaves the
    database as it was. No personal field means no user is needed.

    Every personal writer gets its user here — both `_write_personal`
    callers and `fill_personal_if_unset` — so this is where a user deleted
    since the request authenticated is caught: `live_user.require_live_user`
    raises `UserGone` before the `user_item_state` upsert can fail on its
    foreign key, and before the item statement that precedes it. It takes
    the write lock when the connection has none (G18). `get_db()` then rolls
    back whatever this connection had already written, and a request answers
    as an expired session. Callers that catch `Exception` per record (the
    importers, `archive_history`, the Hardcover pull) record it as that
    record's error and carry on, which is their existing contract.

    `check_live=False` is for `preflight_write` only: it writes nothing and
    runs in the archive preview, which must not take the write lock. The
    funnel checks again at the write.
    """
    if not personal:
        return None
    user_id = household.scope_user(db)
    if user_id is None:
        raise household.UserScopeMissing(
            f"personal field(s) {sorted(personal)} need a user in scope; "
            "open the connection inside household.user_scope(user_id)"
        )
    if check_live:
        live_user.require_live_user(db, user_id)
    return user_id


def _write_personal(db, user_id: int, personal: Mapping[str, Any],
                    where: str, where_params: list[Any]) -> None:
    """Upsert `personal` into `user_item_state` for `user_id`, one row per
    item the `where` matches in this household.

    Writes only the columns supplied: a status change keeps that user's
    dates. A `None` clears its column for this user and for no one else.
    Reads the physical `items` table with the caller's own `WHERE` and the
    household predicate, so it reaches exactly the rows the item statement
    did — `_execute_update` matches trashed rows too.

    When `personal` names a reading status or date (`reading.READ_COLUMNS`),
    it first snapshots each matched item's summary for this user, then
    upserts, then hands the snapshot to `reading.reconcile`, which is keyed
    on the status *changing* and so needs the before-state the upsert
    overwrites (plan R1). The R3 correction it returns (an item moved into
    `reading` or `paused` whose summary still carries a finish date) is
    applied here, so this module stays the only writer of `user_item_state`.
    A rating-only or `hardcover_user_book_id`-only write takes no snapshot.
    When `personal` names the status, the same snapshot then goes to
    `up_next.drop_started`: an item whose status changed to `reading`, `read`
    or `dnf` leaves this user's Up Next queue.
    The write lock is already held: `_personal_user` took it (G18).
    """
    before = None
    if set(personal) & set(reading.READ_COLUMNS):
        before = {
            row["id"]: (None if row["user_id"] is None else
                        (row["reading_status"], row["date_started"], row["date_finished"]))
            for row in db.execute(
                "SELECT i.id, s.user_id, s.reading_status, s.date_started, s.date_finished "
                "FROM items i LEFT JOIN user_item_state s "
                "ON s.item_id = i.id AND s.user_id = ? "
                f"WHERE ({where}) AND i.household_id = {household.SCOPE_SQL}",
                [user_id, *where_params],
            )
        }
    names = list(personal)
    cols = ", ".join(names)
    marks = ", ".join("?" for _ in names)
    updates = ", ".join(f"{n} = excluded.{n}" for n in names)
    db.execute(
        f"INSERT INTO user_item_state (user_id, item_id, {cols}) "
        f"SELECT ?, id, {marks} FROM items "
        f"WHERE ({where}) AND household_id = {household.SCOPE_SQL} "
        f"ON CONFLICT(user_id, item_id) DO UPDATE SET {updates}, "
        "updated_at = datetime('now')",
        [user_id, *(personal[n] for n in names), *where_params],
    )
    if before is None:
        return
    for item_id in reading.reconcile(db, user_id, before):
        db.execute(
            "UPDATE user_item_state SET date_finished = NULL, updated_at = datetime('now') "
            "WHERE user_id = ? AND item_id = ?",
            (user_id, item_id),
        )
    if "reading_status" in personal:
        up_next.drop_started(db, user_id, before, personal["reading_status"])


def _refuse_owned_wishlist(db, wishlisted: bool | None, values: Mapping[str, Any],
                          item_ids: Iterable[int] | None = None) -> None:
    """Refuse the one contradiction the funnel does not allow: an owned item
    on the wishlist. **Runs before any SQL this call writes.**

    Ordering is the whole point (G85). `archive_apply.py`'s `apply_plan` catches
    per-item exceptions into an `errors` list and carries on inside one shared
    transaction, so a raise *after* the insert leaves the item, its copies and
    its tags committed while the report tells the user that item failed. The
    same shape makes an "unchanged row" test untrue: the `db` fixture is one
    `get_db()` block per test and `pytest.raises` swallows the exception
    inside it.

    Ownership is judged *effective*, not submitted. On insert an absent
    `owned` means the `SCHEMA` default of 1, and on a partial update it means
    whatever the row already holds — so `values.get("owned")` alone would let
    `insert_item(db, title="X", wishlisted=True)` create the forbidden state.
    """
    if wishlisted is not True:
        return

    if "owned" in values:
        if _coerce_owned(values["owned"]) == 1:
            raise InvalidWishlisted(i18n.gettext("An owned item cannot be on the wishlist"))
        return

    if item_ids is None:
        # Insert with no `owned` key: the column default applies, and it is 1.
        raise InvalidWishlisted(i18n.gettext("An owned item cannot be on the wishlist"))

    ids = list(item_ids)
    if not ids:
        return
    marks = ", ".join("?" for _ in ids)
    if db.execute(
        f"SELECT 1 FROM items_live WHERE id IN ({marks}) AND owned = 1", ids
    ).fetchone():
        raise InvalidWishlisted(i18n.gettext("An owned item cannot be on the wishlist"))


def preflight_write(db, fields: Mapping[str, Any], *, item_id: int | None = None,
                    defer: Iterable[str] = ()) -> None:
    """Raise what `insert_item` (no `item_id`) or `update_item_fields`
    (`item_id` given) would raise on `fields` before their first write, and
    write nothing.

    For a caller that must write something on a record's behalf *before*
    the funnel call — a get-or-create of the row's location, a platform the
    row will name — and so has to know first that the record will land
    (G85). The archive importer is the one today: a record the funnel
    refused used to leave its platform and its location chain committed.

    The same helpers, in the same order, as the two funnels; only the
    write-time lookups are missing (the Trash twin, which `insert_item`
    resolves rather than refuses). `defer` names fields left out because what
    they point at does not exist yet — a `platform` the caller registers
    next; the funnel checks them again at the write.
    """
    skip = frozenset(defer)
    values = {k: v for k, v in fields.items() if k not in skip}
    wishlisted = _pop_wishlisted(values)
    if item_id is None:
        _validated_names(db, values, _MANAGED, "insert_item")
        values = validate_item_fields(db, values)
        _refuse_owned_wishlist(db, wishlisted, values)
        personal = {k: v for k, v in _pop_personal(values).items() if v is not None}
    else:
        _refuse_owned_wishlist(db, wishlisted, values, [item_id])
        values.pop("updated_at", None)
        _validated_names(db, values, _MANAGED_ON_UPDATE, "update_item_fields")
        values = validate_item_fields(db, values)
        personal = _pop_personal(values)
    _personal_user(db, personal, check_live=False)


def _unowned_before(db, fields: Mapping[str, Any], item_ids: Iterable[int]) -> list[int]:
    """The live ids among `item_ids` that a write of `fields` turns owned.

    Read **before** the UPDATE, which cannot say what it overwrote (G217).
    Reads nothing unless `fields` sets `owned` to 1.
    """
    if "owned" not in fields or _coerce_owned(fields["owned"]) != 1:
        return []
    ids = list(item_ids)
    marks = ", ".join("?" for _ in ids)
    return [row["id"] for row in db.execute(
        f"SELECT id FROM items_live WHERE id IN ({marks}) AND owned = 0", ids)]


def _copy_what_became_owned(db, item_ids: list[int], joins: str, *,
                            shelf_named: bool) -> None:
    """Give each located item that just became owned its first copy.

    `item_ids` is `_unowned_before`'s answer. Runs after the location sync, so
    an item that write already gave a copy, or that had one, is left alone. It
    is the change that counts: `owned = 1` written over an owned item with no
    copies is no evidence of an object.

    An item that still has no location gets the default location of its series,
    if it has one (`series_defaults.bought`): it could get none as a wish.
    """
    if not item_ids:
        return
    marks = ", ".join("?" for _ in item_ids)
    rows = db.execute(
        f"SELECT id, location_id FROM items_live WHERE id IN ({marks}) "
        "AND location_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM copies_live c WHERE c.item_id = items_live.id)",
        item_ids,
    ).fetchall()
    for row in rows:
        item_copies.sync_primary_location(db, row["id"], row["location_id"])
    series_defaults.bought(db, item_ids, joins, shelf_named=shelf_named)


def _apply_membership(db, item_ids: Iterable[int], wishlisted: bool | None,
                      values: Mapping[str, Any]) -> None:
    """Write wishlist membership after the row write.

    Ordered after the item statement and after `sync_primary_location` (G96 —
    the two side tables are independent, but the order is stated so nobody
    moves it). This function only writes; the contradiction was already
    refused by `_refuse_owned_wishlist` before anything was written.
    """
    ids = list(item_ids)
    if not ids:
        return
    if wishlisted is not None:
        lists.set_membership(db, lists.WISHLIST, ids, wishlisted)
    elif "owned" in values and _coerce_owned(values["owned"]) == 1:
        # You do not wish for what you have. This is what makes Shelf Fill's
        # promotion correct without it knowing the list exists.
        lists.set_membership(db, lists.WISHLIST, ids, False)


class ItemId(int):
    """An item id that also says whether the insert funnel *restored* it.

    An `int` subclass rather than a tuple or a dataclass, because
    `insert_item` has 18 call sites and every one of them — plus every test
    double that returns a bare `int` — would otherwise have to change in one
    commit, with a missed one becoming a runtime `TypeError` on a path no E2E
    covers (Komga sync, RomM).

    **Probed 2026-09-20, and these are the limits:** it binds as a sqlite3
    parameter, `json.dumps` renders it as a bare number, and it formats in an
    f-string — so every existing caller keeps working untouched. But
    **arithmetic or `int()` returns a plain `int`**, which silently drops the
    flag. Read `was_restored` *before* the id is transformed or stored
    anywhere that normalises it.
    """

    restored: bool

    def __new__(cls, value, *, restored: bool = False):
        obj = super().__new__(cls, value)
        obj.restored = restored
        return obj


def was_restored(item_id) -> bool:
    """Whether `insert_item` restored this id rather than creating it.

    Takes any int. A plain `int` — from a test double, or from an id that has
    been through arithmetic — answers `False`, which is the safe default: a
    caller that has lost the flag reports "added", never a restore that did
    not happen.
    """
    return isinstance(item_id, ItemId) and item_id.restored


def _trashed_twin(db, values: Mapping[str, Any]):
    """The trashed row holding a slot this insert is about to claim, or None.

    Returns `(row, field)` where `field` is `"isbn"` or `"upc"`. **ISBN wins**
    when the two identifiers hit different rows — it is the more specific
    claim, and the one a person scanning a book is acting on.

    Reads the **physical** table on purpose, because the constraints do: a
    trashed row never gave up its `UNIQUE(isbn, media_type)` or
    `UNIQUE(upc, media_type)` slot (G107). The ISBN-13 and barcode looks need
    **no live-first ordering**, unlike the four non-unique reads elsewhere in
    this program: a trashed row holding a unique slot means there *is* no live
    holder.

    **An old row can be stored under the ISBN-10.** It is the same book, so it
    is looked for after the ISBN-13 and before the barcode, the order the
    archive import's `_trashed_twin_lookup` keeps too (G85). It holds a
    different unique slot, so here a live holder of the ISBN-13 *can* exist.
    Then nothing is found, and the insert fails on that row. The caller holds
    the write lock, so none can appear before the restore.

    Ownership is judged on the *effective* row (G85) — an absent `media_type`
    is the `SCHEMA` default `'book'`, so a caller who omits it is matched
    against the slot the insert would actually claim, not against NULL.

    `upc` is tested `is not None` rather than for truthiness: the UPC index is
    partial (`WHERE upc IS NOT NULL`), so an empty string claims a real slot
    while NULL claims none.

    No identifier in the write means no lookup and no cost.

    **Only the current household's rows.** The constraint is per household
    (`household_id` leads both keys), so another household's twin is simply
    not a collision: it holds a different slot. Nothing restores or names it.
    """
    media_type = values.get("media_type") or "book"

    isbn = values.get("isbn")
    if isbn:
        row = db.execute(
            "SELECT id, title FROM items "
            "WHERE isbn = ? AND media_type = ? AND deleted_at IS NOT NULL "
            "AND household_id = (SELECT household_id FROM temp._scope) LIMIT 1",
            (isbn, media_type),
        ).fetchone()
        if row is not None:
            return row, "isbn"

    isbn10 = values.get("isbn10")
    if isbn10 and db.execute(
        # No trashed row holds the ISBN-13, so any row here is a live one.
        "SELECT 1 FROM items WHERE isbn = ? AND media_type = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (isbn, media_type),
    ).fetchone() is None:
        row = db.execute(
            "SELECT id, title, isbn FROM items "
            "WHERE isbn = ? AND media_type = ? AND deleted_at IS NOT NULL "
            "AND household_id = (SELECT household_id FROM temp._scope) ORDER BY id LIMIT 1",
            (isbn10, media_type),
        ).fetchone()
        if row is not None:
            return row, "isbn"

    upc = values.get("upc")
    if upc is not None:
        row = db.execute(
            "SELECT id, title FROM items "
            "WHERE upc = ? AND media_type = ? AND deleted_at IS NOT NULL "
            "AND household_id = (SELECT household_id FROM temp._scope) LIMIT 1",
            (upc, media_type),
        ).fetchone()
        if row is not None:
            return row, "upc"

    return None


def restore_intent(values: Mapping[str, Any]) -> tuple[dict[str, Any], bool | None]:
    """Check the ownership intent `apply_restored_ownership` will act on, and
    return `(values, wishlisted)` in the shape it takes.

    For a caller that found the trashed row itself rather than through
    `insert_item` — the archive import's `restore` verdict. `insert_item`
    validates before its first write, and so must that caller: the import
    catches a per-record error and then commits, so an `InvalidOwned` or
    `InvalidWishlisted` raised *after* `restore_item` would leave a restored
    row beside a report saying the record failed (G85). Raises exactly what
    the funnel would.
    """
    out = dict(values)
    wishlisted = _pop_wishlisted(out)
    if "owned" in out:
        out["owned"] = _coerce_owned(out["owned"])
    return out, wishlisted


def _bought(db, location_id: int | None) -> dict[str, Any]:
    """The fields that make an unowned item owned, on the shelf chosen with the add.

    One write for both, so the first copy is made once and in the right place
    (G96). No shelf, or one deleted in another tab, leaves the noted shelf
    standing: the purchase is true either way.
    """
    try:
        shelf = validated_location_id(db, location_id)
    except UnknownLocationError:
        shelf = None
    return {"owned": 1} if shelf is None else {"owned": 1, "location_id": shelf}


def apply_restored_ownership(db, item_id: int, values: Mapping[str, Any],
                              wishlisted: bool | None, *,
                              location_id: int | None = None,
                              joins: str = series_defaults.AUTO) -> None:
    """Carry the caller's ownership intent onto a row just restored.

    **Ownership only ever moves toward owned**, which is the rule the existing
    duplicate guards already follow (G100): an add-mode re-add of a trashed
    *wishlist* row yields an owned item, and a wishlist-mode re-add of a
    trashed *owned* row leaves it owned rather than demoting something the
    user already has.

    Effective, not submitted: an absent `owned` on an insert is the `SCHEMA`
    default of 1, so a plain `insert_item(db, title=...)` states the intent
    "owned" even though it names no ownership at all.

    A `wishlisted=True` intent is **skipped, not refused**, when the stored row
    is owned — refusing would turn an ordinary wishlist-mode scan into an
    error about a row the user cannot see.

    An item that is borrowed at present stays borrowed and unowned (#368).

    `location_id` is the shelf a person chose with the add. It is used only
    when the row turns from unowned to owned; an item that was already owned
    keeps its shelf and its copies. An import passes none: a file's location
    is not a shelf someone just chose. `joins` is as in `update_item_fields`.
    """
    incoming_owned = _coerce_owned(values["owned"]) if "owned" in values else 1
    stored = db.execute(
        "SELECT owned FROM items_live WHERE id = ?", (item_id,)
    ).fetchone()
    if stored is None:  # pragma: no cover — restored one statement ago
        return

    if incoming_owned == 1:
        if not stored["owned"] and not borrowings.open_loan(db, item_id):
            update_item_fields(db, item_id, _bought(db, location_id), joins=joins)
        return

    if wishlisted and not stored["owned"]:
        update_item_fields(db, item_id, {"wishlisted": True})


def insert_item(db, fields: Mapping[str, Any] | None = None, *,
                restore_trashed: bool = True, shelf_is_chosen: bool = True,
                joins: str = series_defaults.AUTO, **kwargs) -> int:
    """Insert one row into `items` and return its id.

    Accepts a dict, keyword arguments, or both. Fields whose value is not
    supplied are simply left out of the statement, so the column defaults in
    `SCHEMA` apply — `source` becomes 'manual', `owned` becomes 1,
    `media_type` becomes 'book', and `created_at`/`updated_at` are stamped by
    SQLite. That means the defaults live in exactly one place too.

    Raises `ValueError` on an unknown or database-managed field rather than
    dropping it. A typo in a column name is the failure this module exists to
    make impossible, so it must be loud.

    Raises `ItemValueError` (a `ValueError`) — `InvalidIsbn`,
    `UnknownMediaType`, `UnknownLocationError`, `UnknownPlatform`,
    `InvalidDiscFormat`, `InvalidPieceCount`, `InvalidDigitization`,
    `DigitizationNoteTooLong`, `InvalidReadingStatus`, `InvalidRating`, `InvalidOwned` — when a value fails its invariant; see
    `validate_item_fields`. `sqlite3.IntegrityError` still
    reaches the caller — which now means a **lost race**, exactly as the
    handlers' comments say, rather than an ordinary duplicate: a live twin is
    still caught by the callers' own guards, and a trashed twin is resolved
    here.

    **A third outcome: the slot is held by an item in Trash.** Before the
    `INSERT`, a write carrying an `isbn` or a `upc` looks for a trashed row
    holding the slot it is about to claim, or the same book under its ISBN-10,
    and then:

    - **restores it** (the default), returning that row's id with
      `was_restored` true and **no other stored field changed** — not the
      title, not `source`. A person re-adding something they deleted gets it back as they left it, not overwritten by whatever
      the provider says today. The caller's ownership intent is applied, and
      only ever toward owned (see `apply_restored_ownership`).
      Two exceptions. When that turns an unowned row owned, the row goes on
      this write's `location_id`, the shelf just chosen; an importer passes
      `shelf_is_chosen=False`, and the stored shelf stands. And inside a
      `default_reading_status` block, a restored row whose status is NULL
      takes the default. A status the row already has is never overwritten.
    - **refuses**, with `restore_trashed=False`, raising `IdentifierInTrash`
      and writing nothing. That is the machine path: a background sync must
      not resurrect what a person deleted.

    The return is an `ItemId` — an `int` subclass every existing caller can
    keep treating as an `int`. Read the flag with `was_restored(item_id)`
    **before** the id is transformed (see `ItemId`).

    **Three pending things are applied here**, on this connection, for a row
    inserted or restored: the tags of `tags.default_tags`, the status of
    `default_reading_status`, and the Shelf Fill decision of
    `fill_sessions.claiming`. The last raises `KeyTaken` or `AlreadyResolved`
    (each a `RuntimeError`) when another request already made the decision:
    let it leave the transaction, so the row rolls back with it.

    A row inserted with a `series_name` also gets the tags of that series, and
    its default location when it is owned and has none; `joins` says how
    (`series_defaults`). A restored row does not join: it is the same book,
    back in the series it was in.
    """
    values: dict[str, Any] = dict(fields or {})
    values.update(kwargs)
    # The household the row belongs to: the connection's scope, never the
    # caller's (`household_id` is managed). No scope raises before the first
    # write (G85), as `HouseholdScopeMissing`, not an IntegrityError.
    household_id = household.scope_id(db)
    wishlisted = _pop_wishlisted(values)

    if not values.get("title"):
        raise ValueError(
            "insert_item() requires a non-empty 'title' — items.title is NOT "
            "NULL, and a blank title is unrecoverable in the UI."
        )

    pending_status = _pending_status()
    if (pending_status is not None and values.get("reading_status") is None
            and _status_type(values.get("media_type"))):
        values["reading_status"] = pending_status

    _validated_names(db, values, _MANAGED, "insert_item")
    values = validate_item_fields(db, values)
    _refuse_owned_wishlist(db, wishlisted, values)
    # Personal state (Households 2b, D5): validated with the rest, then taken
    # out. A `None` is dropped — a new row has nothing to clear. Any value
    # left needs a user, checked here, before the first write (G85).
    personal = {k: v for k, v in _pop_personal(values).items() if v is not None}
    personal_user = _personal_user(db, personal)

    # The collision-with-Trash rule. It runs after validation — so the slot is
    # looked up with the canonical ISBN, not the caller's spelling — and
    # **before the first write**, so a refusal leaves nothing behind (G85).
    # A row stored under the ISBN-10 is restored only while no live row holds
    # the ISBN-13, and no unique key guards that: the lock does (G18).
    locked_here = bool(values.get("isbn10")) and not db.in_transaction
    if locked_here:
        db.execute("BEGIN IMMEDIATE")
    hit = _trashed_twin(db, values)
    if hit is not None:
        row, field = hit
        if not restore_trashed:
            if locked_here:
                db.rollback()  # nothing written; the caller may log (G3)
            raise IdentifierInTrash(
                i18n.gettext(
                    "“%(title)s” is in Trash and already uses this %(field)s. Restore it "
                    "from Trash, or delete it permanently, before adding this item."
                ) % {"title": row["title"], "field": field.upper()},
                value=values.get(field),
                field=field,
                item_id=row["id"],
                title=row["title"],
            )
        if restore_item(db, row["id"]):
            # Apart from the purchase and its shelf, no caller value is applied
            # to a restored row, personal state included: each user's row in user_item_state survived the Trash.
            apply_restored_ownership(
                db, row["id"], values, wishlisted,
                location_id=values.get("location_id") if shelf_is_chosen else None, joins=joins)
            if pending_status is not None:
                _restore_default_status(db, row["id"], pending_status)
            tags.attach_pending(db, row["id"])
            fill_sessions.claim_pending(db, row["id"])
            return ItemId(row["id"], restored=True)
        # The row stopped being trashed between the lookup and the write —
        # most add routes hold no `BEGIN IMMEDIATE` around their insert, so
        # this is reachable (G18). Fall through to the INSERT and let the
        # constraint answer, rather than returning an id we did not restore.

    names = [*values, "household_id"]
    assert not set(names) & set(household.PERSONAL_ITEM_COLUMNS), names
    placeholders = ", ".join("?" for _ in names)
    cursor = db.execute(
        f"INSERT INTO items ({', '.join(names)}) VALUES ({placeholders})",
        [*(values[n] for n in values), household_id],
    )
    item_id = ItemId(cursor.lastrowid)
    if personal:
        _write_personal(db, personal_user, personal, "id = ?", [item_id])
    if "location_id" in values:
        item_copies.sync_primary_location(db, item_id, values["location_id"])
    _apply_membership(db, [item_id], wishlisted, values)
    tags.attach_pending(db, item_id)
    series_defaults.joined(db, values.get("series_name"), [item_id], joins)
    # The author index (#117b). Not on the restored-twin return above: a
    # restore changes no field, and the trashed row's index is still there.
    if values.get("authors"):
        author_index.reindex_item(db, item_id, values["authors"])
    fill_sessions.claim_pending(db, item_id)
    return item_id


_pending_reading_status: ContextVar = ContextVar(
    "pending_default_reading_status", default=None
)


@contextmanager
def default_reading_status(raw):
    """Within this block, every item `insert_item` files with no status of
    its own takes `raw` as its reading status, if its type has one.

    `raw` is checked on entry, before the body runs: blank or None means no
    default, anything outside `READING_STATUSES` raises
    `InvalidReadingStatus`. An add route enters the block before its lookup
    or its insert, so a bad value files nothing.

    The holder is emptied on exit, not only unset: a task spawned inside the
    block copies the context, and must not apply it later (as
    `tags.default_tags`).
    """
    status = raw.strip() if isinstance(raw, str) else raw
    status = status or None
    if status is not None and status not in READING_STATUSES:
        raise InvalidReadingStatus(
            i18n.gettext("Invalid reading status: %(value)r") % {"value": status}, value=status
        )
    holder = {"status": status}
    token = _pending_reading_status.set(holder)
    try:
        yield
    finally:
        holder["status"] = None
        _pending_reading_status.reset(token)


def _pending_status() -> str | None:
    """The enclosing `default_reading_status` block's value, else None."""
    holder = _pending_reading_status.get()
    return holder["status"] if holder else None


def _status_type(media_type) -> bool:
    """Whether a row of `media_type` carries a reading status. A missing
    type is the `SCHEMA` default, `book`."""
    return canonical_media_type(media_type or "book") in STATUS_MEDIA_TYPES


def _restore_default_status(db, item_id: int, status: str) -> None:
    """Give a just-restored row the block's status, only when it has none.

    Same connection as the restore (G118). `update_item_fields` re-enters
    `sync_primary_location` only for `location_id`, so this write does not
    touch copies (G96).
    """
    row = db.execute(
        "SELECT reading_status, media_type FROM items_live WHERE id = ?",
        (item_id,),
    ).fetchone()
    if row and row["reading_status"] is None and _status_type(row["media_type"]):
        update_item_fields(db, item_id, {"reading_status": status})


def trashed_record(db, item_id: int) -> dict | None:
    """What the card of a scan that asks first shows of an item **in Trash**,
    or None. A restore leaves every stored field alone, so the card shows the
    stored ones and not the provider's."""
    row = db.execute(
        "SELECT id, title, subtitle, authors, series_name, publisher, publish_year, cover_path, media_type "
        "FROM items WHERE id = ? AND deleted_at IS NOT NULL "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (item_id,),
    ).fetchone()
    return dict(row) if row else None


def trashed_holder(db, values: Mapping[str, Any]) -> dict | None:
    """`trashed_record` of the item in Trash that an insert of `values` would
    restore, or None. `values` holds the media type and the identifiers as the
    insert would claim them: an ISBN-13, or a barcode in its stored form."""
    pair = isbn_svc.canonical_isbn_pair(values["isbn"]) if values.get("isbn") else None
    if pair is not None:
        values = {**values, "isbn": pair[0], "isbn10": pair[1]}
    hit = _trashed_twin(db, values)
    return trashed_record(db, hit[0]["id"]) if hit is not None else None


def trashed_title(db, item_id: int) -> str | None:
    """The title of `item_id` **if it is in Trash**, else None.

    One physical read, for a surface that must name the row blocking an edit.
    The router sends the id and the code; the sentence and the escaping live
    in the template (G58).
    """
    row = db.execute(
        "SELECT title FROM items WHERE id = ? AND deleted_at IS NOT NULL "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (item_id,),
    ).fetchone()
    return row["title"] if row else None


def refuse_trash_collision(db, where: str, where_params: list[Any],
                           values: Mapping[str, Any]) -> None:
    """Refuse an update that would move a live row onto a trashed row's slot.

    The mirror of `insert_item`'s rule, and deliberately **not** symmetric
    with it: this one cannot restore, because the user is editing a
    *different* item and resurrecting someone else's row is the wrong repair.
    It refuses, naming the trashed title and both ways out.

    **It fires on a `media_type`-only change too**, not only on an identifier.
    The slot is `(isbn, media_type)`, so `bulk_update` and Komga's
    `_reclassify_owned_record` can both move a live row onto a trashed row's
    slot without touching an identifier at all — which is how this would
    otherwise reach the database as an `IntegrityError`.

    Skipped entirely unless `values` carries one of the three: a location
    move, a reading-status change and the wishlist writes stay free of any
    lookup at all.

    **Every target is checked before the `UPDATE` runs** (G85), so a bulk
    update over a mixed selection refuses whole and moves nothing — a partial
    application would be the worse outcome, since the user cannot see which
    half landed.

    The trashed lookups read the physical table because the constraints do
    (G107); the target read goes through `items_live`, since a trashed row is
    not something an edit is acting on.
    """
    if not {"isbn", "upc", "media_type"} & set(values):
        return

    targets = db.execute(
        f"SELECT id, isbn, upc, media_type FROM items_live WHERE {where}",
        where_params,
    ).fetchall()

    for row in targets:
        # Effective values: what the row will hold once this update lands.
        isbn = values["isbn"] if "isbn" in values else row["isbn"]
        upc = values["upc"] if "upc" in values else row["upc"]
        media_type = (
            values["media_type"] if "media_type" in values else row["media_type"]
        ) or "book"

        if isbn:
            hit = db.execute(
                "SELECT id, title FROM items WHERE isbn = ? AND media_type = ? "
                "AND deleted_at IS NOT NULL AND id != ? "
                "AND household_id = (SELECT household_id FROM temp._scope)",
                (isbn, media_type, row["id"]),
            ).fetchone()
            if hit is not None:
                raise IdentifierInTrash(
                    i18n.gettext(
                        "“%(title)s” is in Trash and already uses this ISBN. Restore it "
                        "from Trash, or delete it permanently, before using this ISBN here."
                    ) % {"title": hit["title"]},
                    value=isbn, field="isbn",
                    item_id=hit["id"], title=hit["title"],
                )

        if upc is not None:
            hit = db.execute(
                "SELECT id, title FROM items WHERE upc = ? AND media_type = ? "
                "AND deleted_at IS NOT NULL AND id != ? "
                "AND household_id = (SELECT household_id FROM temp._scope)",
                (upc, media_type, row["id"]),
            ).fetchone()
            if hit is not None:
                raise IdentifierInTrash(
                    i18n.gettext(
                        "“%(title)s” is in Trash and already uses this UPC. Restore it "
                        "from Trash, or delete it permanently, before using this UPC here."
                    ) % {"title": hit["title"]},
                    value=upc, field="upc",
                    item_id=hit["id"], title=hit["title"],
                )


# What SQLite reports for each unique identifier of an item, with the code the
# edit form shows for it.
_LIVE_CONFLICTS = {
    "UNIQUE constraint failed: items.household_id, items.isbn, items.media_type": "isbn_conflict",
    "UNIQUE constraint failed: items.household_id, items.upc, items.media_type": "upc_conflict",
}


def live_conflict(error: sqlite3.IntegrityError) -> str | None:
    """The code for a write onto an identifier another **live** item holds, or
    None for any other fault, which the caller must raise again.

    By the constraint and not by the fields written: `media_type` is in both
    keys, so a write that names no identifier can still collide (G279)."""
    return _LIVE_CONFLICTS.get(str(error))


def _execute_update(db, fields: Mapping[str, Any], where: str,
                    where_params: list[Any], who: str) -> tuple[dict[str, Any], int]:
    """Validate names and values, then run the one UPDATE this module holds.

    `updated_at` is always stamped, so an empty `fields` is a bare touch.
    Returns the normalised values and the item's UPDATE row count, so
    compatibility projections use exactly what was written and receipts count
    the same scoped targets, not the later projection or personal-state writes.

    Raises `IdentifierInTrash` before the statement when the update would
    claim a slot a trashed row holds — see `refuse_trash_collision`.
    """
    values = dict(fields)
    if "cover_path" in values:
        values.setdefault("cover_edition_isbn", None)
        values.setdefault("cover_edition_language", None)
    values.pop("updated_at", None)
    _validated_names(db, values, _MANAGED_ON_UPDATE, who)
    values = validate_item_fields(db, values)
    refuse_trash_collision(db, where, where_params, values)
    # Personal state (Households 2b, D5): every key present is taken out,
    # `None` included, since a `None` clears. No user raises here, before the
    # UPDATE (G85). The UPDATE still runs, so `updated_at` is stamped as it
    # always was.
    personal = _pop_personal(values)
    personal_user = _personal_user(db, personal)
    assert not set(values) & set(household.PERSONAL_ITEM_COLUMNS), values
    assignments = [f"{n} = ?" for n in values]
    assignments.append("updated_at = datetime('now')")
    cursor = db.execute(
        f"UPDATE items SET {', '.join(assignments)} "
        f"WHERE ({where}) AND household_id = {household.SCOPE_SQL}",
        [*(values[n] for n in values), *where_params],
    )
    affected = cursor.rowcount
    if personal:
        _write_personal(db, personal_user, personal, where, where_params)
    return values, affected


def update_item_fields(db, item_id: int, fields: Mapping[str, Any], *,
                       joins: str = series_defaults.AUTO) -> None:
    """Update user-supplied fields on one item through the value stage.

    Same name and value contract as `insert_item` (managed on update: `id`,
    `created_at`); always stamps `updated_at`. Raises `ItemValueError` on a
    bad value, `ValueError` on a bad name. Turning an unowned item owned gives
    it a first copy at its location, or at the default location of its series when
    it has none and `fields` names none. When it has copies already and `fields`
    names the shelf of one, that copy becomes the primary
    (`item_copies.lead_with_copy_at`). Writing `visibility = 'private'`
    declines the item's pending borrow requests in the same transaction
    (`borrow_requests.decline_pending_for_items`), here and in the bulk form.
    Writing a `series_name` the item was not in gives it the tags of that
    series, and its default location when it is owned, has none and `fields`
    names none, also in both forms; `joins` says how (`series_defaults`).
    An unowned item that becomes owned was bought, so what the library had
    borrowed is no longer borrowed (`borrowings.end_bought`), in both forms too.
    """
    fields = dict(fields)
    wishlisted = _pop_wishlisted(fields)
    _refuse_owned_wishlist(db, wishlisted, fields, [item_id])
    unowned = _unowned_before(db, fields, [item_id])
    joining = series_defaults.joining(db, fields.get("series_name"), [item_id], joins)

    values, _ = _execute_update(db, fields, "id = ?", [item_id], "update_item_fields")
    series_defaults.joined(db, values.get("series_name"), joining, joins,
                           shelf_named="location_id" in values)
    if values.get("visibility") == "private":
        borrow_requests.decline_pending_for_items(db, [item_id])
    if "authors" in values:
        author_index.reindex_item(db, item_id, values["authors"])
    if "location_id" in values and db.execute(
        "SELECT 1 FROM items_live WHERE id = ?", (item_id,)
    ).fetchone():
        if unowned:
            item_copies.lead_with_copy_at(db, item_id, values["location_id"])
        item_copies.sync_primary_location(db, item_id, values["location_id"])
    _copy_what_became_owned(db, unowned, joins, shelf_named="location_id" in values)
    borrowings.end_bought(db, unowned)
    existing = [
        row["id"] for row in db.execute(
            "SELECT id FROM items_live WHERE id = ?", (item_id,)
        ).fetchall()
    ]
    _apply_membership(db, existing, wishlisted, fields)


def set_location_without_copy(db, item_id: int, location_id: int) -> bool:
    """Set `items.location_id` on an item with no live copy, creating none.

    For a duplicate merge only (`item_merge.merge_into`): the shelf comes from
    an unowned record, where it is a note on a wished-for item and not
    evidence of an object. `update_item_fields` would create a primary copy
    when the kept item is owned. Every other location write belongs there, so
    that the item and its primary copy cannot disagree; the guard in the
    `WHERE` keeps that true here, by matching nothing on an item that has a
    copy.

    Returns whether the row was written.
    """
    _, affected = _execute_update(
        db, {"location_id": location_id},
        "id = ? AND NOT EXISTS (SELECT 1 FROM copies_live c WHERE c.item_id = items.id)",
        [item_id], "set_location_without_copy",
    )
    return affected > 0


def mark_owned_without_copy(db, item_id: int) -> None:
    """Mark an item owned, ending its wish, without giving it a first copy.

    For a duplicate merge only (`item_merge.merge_into`): the kept item is
    owned because the merged-away one was, which says nothing about the shelf
    the kept one was wished for. The copies that exist arrive with the merge.
    Every other ownership write belongs in `update_item_fields`.
    """
    fields = {"owned": 1}
    _execute_update(db, fields, "id = ?", [item_id], "mark_owned_without_copy")
    _apply_membership(db, [item_id], None, fields)


def fill_personal_if_unset(db, item_id: int, name: str, value: Any) -> bool:
    """Set the scope user's personal `name` on `item_id` only if it is NULL.

    Fill-only (plan reading-life R6) for importers and pulls that must never
    overwrite a reader's own value: Goodreads/StoryGraph/LibraryThing CSV
    (T8) and the Hardcover pull (T9). The "only where NULL" test is the
    upsert's own `DO UPDATE ... WHERE`, so it is atomic with the write and
    there is no read between the check and the change (G18). `value` goes
    through the same validation as any funnel write, and a value that
    validates to `None` (`None`, `""`) writes nothing. Returns True when this call stored the value. Needs a user in
    scope (`UserScopeMissing`); a trashed item or one outside the household
    matches no row and returns False. A reading column
    (`reading.READ_COLUMNS`) raises `ValueError`: every caller fills
    `rating`, and a status filled here would record no read.
    """
    if name not in household.PERSONAL_ITEM_COLUMNS:
        raise ValueError(f"{name!r} is not a personal item column")
    if name in reading.READ_COLUMNS:
        # A status or date filled here would bypass the reconciler, and the
        # summary would describe a read that was never recorded (plan R1).
        raise ValueError(
            f"{name!r} is a reading column; write it through update_item_fields "
            "so its read is recorded"
        )
    values = validate_item_fields(db, {name: value})
    # After validation, not before: a blank string normalises to None, and
    # it must write nothing either (no all-NULL row, no `updated_at` bump).
    if values[name] is None:
        return False
    user_id = _personal_user(db, values)
    cursor = db.execute(
        f"INSERT INTO user_item_state (user_id, item_id, {name}) "
        "SELECT ?, id, ? FROM items_live WHERE id = ? "
        f"ON CONFLICT(user_id, item_id) DO UPDATE SET {name} = excluded.{name}, "
        f"updated_at = datetime('now') WHERE user_item_state.{name} IS NULL",
        [user_id, values[name], item_id],
    )
    return cursor.rowcount > 0


def clear_hardcover_user_book_ids(db, user_id: int) -> int:
    """Forget every Hardcover user-book id `user_id` holds; return how many.

    The reader's Hardcover read ids go in the same call, on this connection and
    in this transaction (`reading.clear_hardcover_read_ids`): they name reads in
    the same old account. The count returned is of user-book ids only.

    Called by `hardcover.bind_account` when the reader's token now answers
    for a different Hardcover account: each stored id names an entry in the
    old account's library, and sending it under the new token would update
    someone else's entry (#285).

    Deliberately unscoped by household. `user_item_state` has no
    `household_id`: the ids are the reader's own in every library they
    belong to, so a switch must clear them all, not only the connection's
    household. Trashed items' rows are cleared too — they hold the same
    stale ids, and a restore would bring them back. The user is named
    explicitly rather than read from the scope, and the caller has already
    checked the user is live.
    """
    cursor = db.execute(
        "UPDATE user_item_state SET hardcover_user_book_id = NULL, "
        "updated_at = datetime('now') "
        "WHERE user_id = ? AND hardcover_user_book_id IS NOT NULL",
        (user_id,),
    )
    reading.clear_hardcover_read_ids(db, user_id)
    return cursor.rowcount


def update_items_fields(db, item_ids: Iterable[int],
                        fields: Mapping[str, Any], *,
                        joins: str = series_defaults.AUTO) -> int:
    """Bulk form: validated once, returning the number of scoped targets.

    Accepted assignments count even if a value was already equal. Like the
    native write, this includes Trash targets; it changes no eligibility.
    """
    ids = list(item_ids)
    if not ids:
        return 0
    marks = ", ".join("?" for _ in ids)

    fields = dict(fields)
    wishlisted = _pop_wishlisted(fields)
    _refuse_owned_wishlist(db, wishlisted, fields, ids)
    unowned = _unowned_before(db, fields, ids)
    joining = series_defaults.joining(db, fields.get("series_name"), ids, joins)

    values, affected = _execute_update(db, fields, f"id IN ({marks})", ids, "update_items_fields")
    series_defaults.joined(db, values.get("series_name"), joining, joins,
                           shelf_named="location_id" in values)
    if values.get("visibility") == "private":
        borrow_requests.decline_pending_for_items(db, ids)
    if "authors" in values:
        author_index.reindex_items(db, ids, values["authors"])
    existing_ids = [
        row["id"] for row in db.execute(
            f"SELECT id FROM items_live WHERE id IN ({marks})", ids
        ).fetchall()
    ]
    if "location_id" in values:
        for item_id in existing_ids:
            if item_id in unowned:
                item_copies.lead_with_copy_at(db, item_id, values["location_id"])
            item_copies.sync_primary_location(db, item_id, values["location_id"])
    _copy_what_became_owned(db, unowned, joins, shelf_named="location_id" in values)
    borrowings.end_bought(db, unowned)
    _apply_membership(db, existing_ids, wishlisted, fields)
    return affected


def promote_wishlisted(db, item_id: int, *, location_id: int | None) -> bool:
    """Mark a wishlisted item owned — Add mode scanning a book you bought.

    Returns True when the item was on the wishlist and is now owned (the
    `owned = 1` write removes the membership, see `_apply_membership`), and
    False, writing nothing, for an owned or a neither item (#125), and for one
    that is borrowed at present: having it in the hand is no purchase (#368).

    `location_id` is the shelf chosen with the add, and beats the one noted on
    the wish. It has no default, so a new caller cannot forget it. None, or a
    shelf that no longer exists, leaves the noted shelf standing.

    Runs on the caller's connection and transaction, and callers hold
    `BEGIN IMMEDIATE` across the duplicate read that found `item_id` (G18).
    It never logs: a log handler opening its own connection would wait on
    that same lock (G3).

    Buying a wishlisted item answers a Shelf Fill decision as an insert does,
    so it consumes the same claim and may raise as `insert_item` does. The claim
    runs last, so an open session's own shelf wins.
    """
    if not lists.is_member(db, lists.WISHLIST, item_id) or borrowings.open_loan(db, item_id):
        return False
    update_item_fields(db, item_id, _bought(db, location_id))
    fill_sessions.claim_pending(db, item_id)
    return True


def trash_item(db, item_id: int, *, at: str | None = None) -> bool:
    """Move one item to Trash, and return whether this call moved it.

    Stamps `deleted_at`, which hides the row from `items_live` and — because
    `copies_live` joins the items relation — every one of its copies, with no
    write to `item_copies` at all. `scan_log`, loans and wishlist membership
    are left exactly as they are, so a restore finds the item as the user left
    it.

    `at`, when given, replaces the current time as the value written into
    `deleted_at` (via `COALESCE(?, datetime('now'))`). This funnel does not
    validate it — it is trusted verbatim. The one caller that will ever pass
    a non-None value is the archive import, replaying a source's own deletion
    timestamp so the retention clock does not restart on re-import; that
    caller validates `at` before this function's first write. Every existing
    caller passes nothing, and gets `datetime('now')` exactly as before.

    Guarded on the current state, so a second call on an already-trashed row
    writes nothing and returns `False`. That is what lets a caller treat the
    return as "I am the one who trashed it" rather than re-reading the row.

    The three soft delete sites call this: the item page's and Browse's
    Delete (`routers/items.delete_item`) and the Audiobookshelf excluded-
    library cleanup. Only Trash's Delete permanently removes the row
    (`services/trash.purge_item`).

    Caller must hold the write lock. The row is not re-read first — the guard
    is in the statement, which is one serialized unit, rather than in a bare
    `SELECT` that would take no lock under sqlite3's deferred isolation (G18).
    It never logs: a log handler opening its own connection would wait on that
    same lock (G3).

    A call that moves the row also declines the item's pending borrow
    requests, in the same transaction (`borrow_requests.decline_pending_for_items`);
    `restore_item` reopens none of them.
    """
    cursor = db.execute(
        "UPDATE items SET deleted_at = COALESCE(?, datetime('now')), "
        "updated_at = datetime('now') "
        "WHERE id = ? AND deleted_at IS NULL AND household_id = (SELECT household_id FROM temp._scope)",
        (at, item_id),
    )
    trash.invalidate(db)
    if cursor.rowcount > 0:
        borrow_requests.decline_pending_for_items(db, [item_id])
    return cursor.rowcount > 0


def restore_item(db, item_id: int) -> bool:
    """Bring one item back from Trash, and return whether this call moved it.

    The mirror of `trash_item`, guarded the same way: a row that is not
    trashed is left alone and `False` comes back. **A restore cannot collide** —
    a trashed row never gave up its `UNIQUE(isbn, media_type)` or
    `UNIQUE(upc, media_type)` slot, so nothing else can have taken it
    meanwhile.

    The `False` return is load-bearing for `insert_item`'s restore path: most
    add routes hold no `BEGIN IMMEDIATE` around their insert, so the row can
    stop being trashed between that path's lookup and this write. Falling
    through to the ordinary `INSERT` on `False` is what keeps the funnel from
    returning an id it did not restore (G18).

    Restoring an item does not touch its copies: their own `deleted_at` was
    never written, so they return with it. Same lock and logging rules as
    `trash_item`.
    """
    cursor = db.execute(
        "UPDATE items SET deleted_at = NULL, updated_at = datetime('now') "
        "WHERE id = ? AND deleted_at IS NOT NULL AND household_id = (SELECT household_id FROM temp._scope)",
        (item_id,),
    )
    restored = cursor.rowcount > 0
    if restored:
        trash.settle_marker(db)
    trash.invalidate(db)
    return restored
