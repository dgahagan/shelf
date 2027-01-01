"""Portable library archive — the import apply: writes a staged plan into this
instance's database. `apply_plan` is its entry, and `merge_archive` plans and
applies in one call.
"""
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from app import household, live_user
from app.services import archive_borrowed, archive_borrowers
from app.services import archive_format
from app.services import archive_history
from app.services import archive_match
from app.services import archive_messages
from app.services import archive_plan
from app.services import archive_reader
from app.services import archive_tmp, archive_values
from app import config
# Imported by name, not called through `app.database`, so a test can patch the
# registry read `apply_plan` makes and probe the lock it is taken under (G18).
from app.database import get_game_platforms
from app.services import isbn as isbn_svc
from app.services import item_contents
from app.services import item_copies
from app.services import covers
from app.services import locations as locations_svc
from app.services import item_write
from app.services import reading
from app.services import series_defaults
from app.services.item_write import insert_item, update_item_fields, was_restored


def import_tmp_path() -> Path:
    """A fresh `shelf_import_*.zip` per call; see `archive_tmp`."""
    return archive_tmp.new_tmp_zip("shelf_import_")




def _provision_platform(db, entry: dict, known: set[str]) -> None:
    """Register an archive's game platform in this instance's registry.

    `INSERT OR IGNORE`: a slug that is already registered keeps its local
    name and sort order. `game_platforms` is instance-global (no
    `household_id`), which is why only a server admin's import may reach
    this. Called by the first selected record that needs the slug, after
    that record's own preflight and before its first dependent write (G85).
    """
    db.execute(
        "INSERT OR IGNORE INTO game_platforms (slug, name, sort_order) VALUES (?, ?, ?)",
        (entry["slug"], entry["name"], entry["sort_order"]),
    )
    known.add(entry["slug"])




def _import_copies(db, real_id: int, copies: list[dict] | None, get_location_id,
                   errors: list[str], archive_id, title: str) -> None:
    """Write a validated `copies` array onto a freshly created item.

    For an owned, located item `insert_item` has already created a primary
    copy (via `sync_primary_location`), so the array's primary *reconciles*
    that row rather than inserting a second one — the partial unique index
    `idx_item_copies_one_primary` would raise. Any other item has none yet.

    `None` (no `copies` key) leaves that placeholder alone, which is the
    pre-0.38.0 behaviour. An explicit `[]` deletes it: the archive said this
    located item has no physical copies, and keeping a copy the archive did not
    describe would break the round trip. `items.location_id` is deliberately
    left set — a located zero-copy item is the state G86 names. B3.

    A `copy_barcode` already used by another item is dropped and reported:
    the column is UNIQUE collection-wide, and losing a barcode is a far
    smaller loss than losing the copy.

    A copy the archive has in Trash, or that had left, is written live, then
    replayed in `copy_number` order once every copy is in place, by
    `item_copies.trash_copy` with its own deletion date or by `depart_copy`.
    Only those funnels stamp a copy, and their `_settle_after_removal` owns
    the seam (G96, G107). A departure is a past fact, so the form's questions
    about loans and ownership are not asked. The item must still be live when
    that runs, so the caller trashes a deleted item afterwards.
    An array with no live copy carries no primary, so the placeholder goes
    first, exactly as it does for `[]`.
    """
    if copies is None:
        return
    if not copies:
        item_copies.delete_copies_for_item(db, real_id)
        return
    if not any(c["is_primary"] for c in copies):
        item_copies.delete_copies_for_item(db, real_id)

    existing_primary = db.execute(
        "SELECT id FROM copies_live WHERE item_id = ? AND is_primary = 1",
        (real_id,),
    ).fetchone()

    # Primary first, because UNIQUE(item_id, copy_number) makes the order
    # load-bearing: the placeholder row still holds copy_number 1, so an
    # archive whose primary is copy 2 would collide when copy 1 inserted ahead
    # of the reconciliation. Reconciling first frees the number. B2.
    to_replay: list[tuple[int, int, dict]] = []
    for copy in sorted(copies, key=lambda c: (not c["is_primary"], c["copy_number"])):
        fields = {
            "copy_number": copy["copy_number"],
            "location_id": get_location_id(copy.get("location")),
            "is_primary": copy["is_primary"],
        }
        for column in ("position_order", "condition", "acquired_date",
                       "acquisition_source", "acquisition_price",
                       "provenance", "notes"):
            fields[column] = copy.get(column)

        barcode = (copy.get("copy_barcode") or "").strip() or None
        if barcode:
            clash = db.execute(
                # The global UNIQUE on copy_barcode; another household's
                # holder is not named (Households 1a).
                "SELECT c.item_id AS item_id, "
                "(SELECT household_id FROM items WHERE id = c.item_id) = (SELECT household_id FROM temp._scope) AS ours "
                "FROM item_copies c WHERE c.copy_barcode = ?",
                (barcode,),
            ).fetchone()
            if clash:
                errors.append(archive_messages.record(
                    archive_id, archive_messages.copy_without_barcode(
                        copy["copy_number"], barcode, clash["item_id"] if clash["ours"] else None), title))
                barcode = None
        fields["copy_barcode"] = barcode

        if copy["is_primary"] and existing_primary:
            # `position_order` is passed explicitly, so update_copy's
            # location-change clearing rule does not fire and the archived
            # shelf position survives the reconciliation.
            item_copies.update_copy(db, existing_primary["id"], fields)
        else:
            copy_id = item_copies.insert_copy(db, {"item_id": real_id, **fields})
            if copy.get("deleted_at") is not None or copy.get("left_on") is not None:
                to_replay.append((copy["copy_number"], copy_id, copy))

    for _number, copy_id, copy in sorted(to_replay):  # the numbers are unique
        if copy.get("left_on") is not None:
            item_copies.depart_copy(
                db, copy_id, on=copy["left_on"], reason=copy["left_reason"],
                note=copy["left_note"])
            continue
        stamp = copy["deleted_at"]
        item_copies.trash_copy(
            db, copy_id, at=None if stamp == archive_reader.DELETED_NOW else stamp,
        )


# ---------------------------------------------------------------------------
# Merge importer — installs a validated ArchiveReader's library.json into
# this instance. Never opens an HTTP client: covers come from the zip only
# (via reader.read_cover), which is the whole point of #16.
# ---------------------------------------------------------------------------

_NAME_TABLES = {"locations", "tags"}




def _get_or_create_by_name(db, table: str, name: str | None, extra: dict | None = None) -> int | None:
    """Get-or-create a row in `table` (locations/tags — both have a
    UNIQUE `name` column) by NOCASE name match. Borrowers resolve through
    `_get_or_create_borrower` instead. Never touches an existing
    row's other columns — `extra` only applies to a newly inserted row."""
    if table not in _NAME_TABLES:
        raise ValueError(f"unexpected get-or-create table: {table}")
    name = (name or "").strip()
    if not name:
        return None
    # This household's row only. The lookup and the insert are both this
    # household's, and the name key is per household (Households 1b), so a
    # name another household owns is no collision.
    row = db.execute(
        f"SELECT id FROM {table} WHERE name = ? COLLATE NOCASE "
        f"AND household_id = {household.SCOPE_SQL}",
        (name,),
    ).fetchone()
    if row:
        return row["id"]
    cols = ["name", "household_id"] + list((extra or {}).keys())
    values = [name, household.scope_id(db)] + list((extra or {}).values())
    placeholders = ", ".join("?" for _ in cols)
    cursor = db.execute(
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})", values
    )
    return cursor.lastrowid




def _get_or_create_borrower(db, name: str | None, taken) -> int | None:
    """The borrower row an imported borrower name lands on, created if needed.

    Resolved by `archive_borrowers.resolve_borrower`, the one resolver the preview
    calls too, so the preview names exactly the rows apply creates (codex-B1).
    A name matches only a row **linked to no account**: an archive carries no
    account, so an imported loan never lands on a linked borrower, where it
    would appear in that account's Borrowing view (borrow requests, codex-R1).
    A name held only by a linked row takes decision 6's suffix — `Sam (2)`,
    `Sam (3)`. `taken` is the ids other archive names in this run already
    resolved to, so two distinct archive names never share one row. Never
    touches an existing row."""
    name = (name or "").strip()
    if not name:
        return None
    row_id, new_name = archive_borrowers.resolve_borrower(
        name, archive_borrowers.borrower_rows(db), taken)
    if row_id is not None:
        return row_id
    return db.execute(
        "INSERT INTO borrowers (name, household_id) VALUES (?, ?)",
        (new_name, household.scope_id(db)),
    ).lastrowid


def _location_resolver(db, tree: list[dict], cache: dict[str, int]):
    """Return `get_location_id(name)`: the id of the location `name` names in
    this household, creating it (and any missing tree ancestors) if needed.

    `tree` is the reader's validated `locations` list. To resolve a name:

      1. the run's location cache (`ImportRun.location_cache`, so a
         rolled-back record's entries roll back with it), keyed by the
         **exact** stripped name — never `casefold()`, which would merge
         `Straße` and `Strasse`, two rows SQLite's ASCII-only `NOCASE`
         keeps apart;
      2. `locations_svc.find_by_path`, the case-insensitive full-path match.
         A hit is reused untouched. The node's own path is looked up before
         its parent, so a destination holding a flat `Office / Shelf 2` root
         reuses it and no `Office` row is made;
      3. on a miss, a tree node is created under its resolved parent with its
         own label and sort order. A legacy root, or a name the tree does not
         list (a v1/v2 file, a hand-made reference), is created as a root
         named by the whole name — never split on `" / "`.

    `create_location` refuses a sibling with the same label case-insensitively
    (`DuplicateLocation`). After a `NOCASE` full-path miss that cannot happen
    for a validated tree, because the sibling check and `find_by_path` fold
    the same ASCII way. If it ever does, it raises: from apply_plan's
    top-level pass that is outside the per-item `try`, so the whole import
    rolls back with `get_db()`; on demand the record's savepoint rolls back
    the ancestors it created, and the raise lands in that record's error.

    Iterative rather than recursive, so a deep hand-made tree cannot exhaust
    the stack.
    """
    nodes = {entry["name"]: entry for entry in tree}
    folded = archive_plan._folded_nodes(nodes)

    def get_location_id(name):
        name = (name or "").strip()
        if not name:
            return None
        if name in cache:
            return cache[name]
        # A case variant of a tree node is that node (`_tree_name`): the
        # same row to `find_by_path`, and on a miss it is built as the tree
        # says, under its parent, not as a root named by the variant.
        canon = archive_plan._tree_name(name, nodes, folded)
        # Walk up until a name is known (cached or already in the table),
        # then create the missing nodes back down, parents first.
        missing: list[str] = []
        current = canon
        parent_id = None
        while current is not None:
            if current in cache:
                parent_id = cache[current]
                break
            found = locations_svc.find_by_path(db, current)
            if found is not None:
                cache[current] = found
                parent_id = found
                break
            missing.append(current)
            node = nodes.get(current)
            current = node["parent"] if node and node["label"] is not None else None
        for path in reversed(missing):
            node = nodes.get(path)
            if node is not None and node["label"] is not None:
                created = locations_svc.create_location(
                    db, node["label"], parent_id=parent_id,
                    sort_order=node["sort_order"])
            else:
                created = locations_svc.create_location(
                    db, path, sort_order=node["sort_order"] if node else 0)
            cache[path] = created
            parent_id = created
        cache[name] = cache[canon]
        return cache[name]

    return get_location_id


def _merge_series(db, series_list: list[dict], get_tag_id, tree: set[str],
                  get_location_id) -> None:
    """get-or-create series_meta rows by NOCASE name — never overwrite an
    existing row's columns (existing instance wins on e.g. synopsis
    conflicts, per the frozen import semantics). Its tags and its default
    location follow that rule too: each is taken only when the local series has
    none."""
    for s in series_list or []:
        name = (s.get("name") or "").strip()
        if not name:
            continue
        series_defaults.import_tags(db, s, get_tag_id)
        existing = db.execute(
            "SELECT name FROM series_meta_live WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()
        if not existing:
            db.execute(
                "INSERT INTO series_meta (name, description, source, complete, "
                "hc_total, hc_missing, hc_checked_at, updated_at, household_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name, s.get("description"), s.get("source"), *archive_values.series_numbers(s),
                    s.get("hc_checked_at"), s.get("updated_at"), household.scope_id(db),
                ),
            )
        series_defaults.import_location(db, s, tree, get_location_id)




def _apply_item_update(db, item_id: int, item: dict, loc_name: str | None,
                       get_location_id, provision_platform=None, *, same_title: int) -> None:
    """Refresh an existing item's metadata columns from an archive item —
    `_update_fields` says which.

    **`location_id` obeys that same discipline, which it did not before.**
    `update_item_fields` routes a location change into
    `sync_primary_location`, so overwriting it dragged the matched item's real
    primary copy to the archive's shelf on every re-import — a silent
    relocation of a physical object (B1). A located item therefore keeps the
    location it has, exactly as it keeps a non-empty `notes`. An item with no
    location at all is still filled in: that is enrichment, not relocation,
    and it is the only-overwrite-an-empty-value rule applied rather than
    broken.

    The archive's location is resolved *lazily* for the same reason. Calling
    `get_location_id` unconditionally created the archive's location as a side
    effect of an update that was never going to use it.
    """
    # Every refusal the update can meet, HERE rather than inside
    # update_item_fields below. The platform registration and the location
    # block that follow both write, and apply_plan runs the whole import in
    # one transaction under a broad per-item except — so a refusal raised by
    # the update would land after them, committed beside a report that says
    # this record failed (G85).
    pre = archive_plan._record_preflight(db, "update", item, item_id, same_title=same_title)
    updates = pre["updates"]
    # The record's platform decision was made by the caller before this
    # function ran (an unknown slug never gets here). A slug the importer may
    # register is registered now — after every refusal and before the
    # location block (G85).
    if provision_platform is not None:
        provision_platform()

    if (loc_name or "").strip():
        current = db.execute(
            "SELECT location_id FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        if current is not None and current["location_id"] is None:
            updates["location_id"] = get_location_id(loc_name)

    update_item_fields(db, item_id, updates, joins=series_defaults.NOT_A_JOIN)
    item_contents.import_archived(db, item_id, pre["contents"])




def _install_cover(reader: archive_reader.ArchiveReader, item_id: int, arcname: str) -> bool:
    """Validated cover bytes (reader.read_cover applies covers.py's
    magic-byte + size checks) written to data/covers/<item_id>.jpg. Returns
    False (never raises) when the entry is absent or not a plausible
    image — one bad cover shouldn't abort an otherwise good import."""
    data = reader.read_cover(arcname)
    if data is None:
        return False
    return covers.store_cover(f"{item_id}.jpg", data) is not None


@dataclass(frozen=True)
class _CoverStep:
    """A cover a record decided to install: the decision is made inside the
    record, the file and the `cover_path` write wait for `_land`."""
    item_id: int
    arcname: str
    counter: str  # "covers_installed" or "covers_replaced"


@dataclass(frozen=True)
class _Landed:
    """What a record hands back for after it returns: its `id_map` entry
    (created rows only, G27) and its cover step."""
    id_entry: tuple | None = None
    cover: _CoverStep | None = None


def _land(run: "ImportRun", landed: "_Landed | None", item: dict) -> None:
    """The steps that wait until a record has returned: map a created id,
    then install the record's cover. A cover failure is reported and the
    import carries on, as it always has; the one `UPDATE` leaves nothing
    behind when it fails."""
    if landed is None:
        return
    if landed.id_entry is not None:
        key, real_id = landed.id_entry
        run.id_map[key] = real_id
    step = landed.cover
    if step is None:
        return
    try:
        if _install_cover(run.reader, step.item_id, step.arcname):
            covers.set_item_cover(run.db, step.item_id,
                                  f"covers/{step.item_id}.jpg", touch=False)
            setattr(run, step.counter, getattr(run, step.counter) + 1)
    except Exception as e:
        run.errors.append(archive_messages.record(
            item.get("id"), archive_messages.cover_not_installed(archive_messages.refusal(e)), archive_messages.title_of(item)))




# ---------------------------------------------------------------------------
# Selective apply — execute a plan, honoring the user's toggles.
# ---------------------------------------------------------------------------

SELECTION_DEFAULTS = {
    "include_creates": True,
    "include_updates": True,   # meaningful only in update mode
    "covers": True,            # install covers for items that lack one
    "replace_covers": False,   # overwrite an existing cover — always opt-in
    "reading_log": True,
    "checkouts": True,
    "valuation_history": True,
}


def normalize_selection(selection: dict | None = None) -> dict:
    """Fill a partial selection out with the defaults, coercing to bool.

    Every toggle defaults on except `replace_covers`, which is opt-in
    everywhere — service, both new endpoints, the legacy endpoint, and the
    UI. Unknown keys are ignored."""
    sel = dict(SELECTION_DEFAULTS)
    for key in SELECTION_DEFAULTS:
        if selection and key in selection:
            sel[key] = bool(selection[key])
    return sel



_COUNTERS = ("imported", "restored_count", "trashed", "updated", "skipped",
             "drifted", "covers_installed", "covers_replaced")


@dataclass(frozen=True)
class _RunMark:
    """The run state a savepoint restores on rollback (design § 2): the
    counters and `deselected` by value, `errors` and the three add-only name
    caches by length, `known_platforms` by contents. `planned` is not
    marked: a consumed plan record stays consumed. `id_map` is not marked:
    it is written only after a record is released."""
    counters: tuple
    deselected: dict
    errors: int
    tags: int
    borrowers: int
    locations: int
    platforms: frozenset


@dataclass
class ImportRun:
    """One `apply_plan` call's state, carried through its per-record and
    post-loop functions so each takes one argument instead of a dozen.

    It holds the caller's `db`, never a connection of its own (G174). The
    counters, `errors`, `deselected`, the name caches and `id_map` are
    written only through the run, so everything one record does is reachable
    from `run` — `_apply_record` and its three callees, plus `_land`, which
    writes the record's `id_map` entry and cover after it returns — and
    everything it does inside its savepoint rolls back with it (`mark`,
    `rewind`, `savepoint`).
    """
    db: object
    reader: archive_reader.ArchiveReader
    sel: dict
    mode: str
    may_create_platforms: bool
    library: dict
    cover_names: set[str]

    imported: int = 0
    restored_count: int = 0
    trashed: int = 0
    updated: int = 0
    skipped: int = 0
    drifted: int = 0
    covers_installed: int = 0
    covers_replaced: int = 0
    errors: list[str] = field(default_factory=list)
    deselected: dict = field(default_factory=lambda: {
        "creates": 0, "updates": 0, "covers": 0,
        "reading_log": 0, "checkouts": 0, "valuation_history": 0,
    })

    by_pos: dict[int, dict] | None = None
    planned: dict[object, deque] = field(default_factory=dict)

    tag_cache: dict[str, int | None] = field(default_factory=dict)
    borrower_cache: dict[str, int | None] = field(default_factory=dict)
    location_cache: dict[str, int] = field(default_factory=dict)  # _location_resolver's
    tag_scopes: dict[str, str] = field(default_factory=dict)

    get_location_id: object = None
    refused_refs: dict = field(default_factory=dict)
    known_platforms: set[str] = field(default_factory=set)
    archived_platforms: dict = field(default_factory=dict)
    platform: partial | None = None  # `_platform_decision` for this run
    id_map: dict[object, int] = field(default_factory=dict)  # archive ref key (archive_plan._ref_key) -> new real id (created items only)
    pre_import_max_id: int = 0
    paired: object = None  # archive_pairs.Paired
    set_aside: list[tuple[str, str]] = field(default_factory=list)
    # Ref keys whose future finish date is in `errors`, so their reads do not repeat it.
    finish_reported: set = field(default_factory=set)

    def get_tag_id(self, name):
        key = (name or "").strip().casefold()
        if not key:
            return None
        if key not in self.tag_cache:
            scope = self.tag_scopes.get(key)
            extra = {"media_type": scope} if scope else None
            self.tag_cache[key] = _get_or_create_by_name(self.db, "tags", name, extra)
        return self.tag_cache[key]

    def get_borrower_id(self, name):
        # The preview keys its claims the same way (`archive_borrowers.borrower_key`).
        key = archive_borrowers.borrower_key(name or "")
        if not key:
            return None
        if key not in self.borrower_cache:
            taken = {v for v in self.borrower_cache.values() if v is not None}
            self.borrower_cache[key] = _get_or_create_borrower(self.db, name, taken)
        return self.borrower_cache[key]

    def mark(self) -> _RunMark:
        return _RunMark(
            counters=tuple(getattr(self, c) for c in _COUNTERS),
            deselected=dict(self.deselected), errors=len(self.errors),
            tags=len(self.tag_cache), borrowers=len(self.borrower_cache),
            locations=len(self.location_cache),
            platforms=frozenset(self.known_platforms))

    def rewind(self, mark: _RunMark) -> None:
        """Put the run back as it was at `mark`. The caches are add-only and
        dicts keep insertion order, so the keys past the marked length are
        exactly the record's."""
        for name, value in zip(_COUNTERS, mark.counters):
            setattr(self, name, value)
        self.deselected.update(mark.deselected)
        del self.errors[mark.errors:]
        for cache, n in ((self.tag_cache, mark.tags),
                         (self.borrower_cache, mark.borrowers),
                         (self.location_cache, mark.locations)):
            for key in list(cache)[n:]:
                del cache[key]
        # In place: `_provision_platform` partials hold this set object.
        self.known_platforms.clear()
        self.known_platforms.update(mark.platforms)

    @contextmanager
    def savepoint(self, name: str):
        """Run the block in `SAVEPOINT name`: released if it returns; rolled
        back with the run state (`rewind`) if it raises, and the exception
        re-raised for the caller to report.

        Only inside an open transaction: with none, `RELEASE` commits (G16),
        and a later failure could no longer roll the import back. Any
        failure of the machinery itself — no transaction, a `SAVEPOINT`,
        `RELEASE`, `ROLLBACK TO` or rewind that raises — is an
        `ArchiveSavepointError`, which every caller re-raises so the whole
        import aborts. `name` is a module literal, never archive input.
        """
        db = self.db
        if not db.in_transaction:
            raise archive_format.ArchiveSavepointError(
                f"savepoint {name} needs an open transaction (G16)")
        mark = self.mark()
        try:
            db.execute(f"SAVEPOINT {name}")
        except Exception as e:
            raise archive_format.ArchiveSavepointError(
                f"savepoint {name} not taken — {e}") from e
        try:
            yield
        except archive_format.ArchiveSavepointError:
            raise  # an inner savepoint already failed: abort, do not touch
        except Exception:
            try:
                db.execute(f"ROLLBACK TO {name}")
                db.execute(f"RELEASE {name}")
                self.rewind(mark)
            except Exception as e:
                raise archive_format.ArchiveSavepointError(
                    f"savepoint {name} not rolled back — {e}") from e
            raise
        try:
            db.execute(f"RELEASE {name}")
        except Exception as e:
            raise archive_format.ArchiveSavepointError(
                f"savepoint {name} not released — {e}") from e


def apply_plan(db, reader: archive_reader.ArchiveReader, plan: dict, selection: dict | None = None,
               *, may_create_platforms: bool = False) -> dict:
    """Execute a plan produced by archive_plan.plan_archive, honoring `selection`.

    The mode comes from the plan, not from the caller: you apply what you
    reviewed. Each item is re-classified with the same lookups archive_plan.plan_archive
    used, and acted on **only** where the fresh verdict equals the planned
    one — anything that moved between plan and apply is left alone and
    counted in `drifted`. Work the user switched off is counted in
    `deselected` instead.

    Cover semantics (changed from v1, deliberately — design decision 4): an
    archive cover installs only onto an item that has no local cover file.
    Overwriting an existing cover happens only under `replace_covers` and is
    counted separately in `covers_replaced`; it is not counted as
    "deselected", since it is opt-in rather than opted-out.

    Returns the v1 report keys plus `restored`, `trashed`, `covers_replaced`,
    `drifted`, `deselected`, `set_aside` and `set_aside_count`. The item counts are disjoint: a row brought
    back from Trash is `restored`, and a row created straight into Trash is
    `trashed` — neither is also `imported`. Never opens an HTTP client — covers come from the zip via
    reader.read_cover only. `errors` is a sample of at most 20; `error_count`
    is the total.

    `may_create_platforms` is the *applying* request's server-admin status,
    never read from the staged plan, so a stale plan cannot widen what apply
    does. Platform refusals are recomputed here with the same
    `archive_plan._platform_decision` the plan used.
    """
    sel = normalize_selection(selection)
    mode = plan.get("mode")
    if mode not in ("skip", "update"):
        mode = "skip"
    library = reader.library
    cover_names = reader.cover_names

    run = ImportRun(db=db, reader=reader, sel=sel, mode=mode,
                    may_create_platforms=may_create_platforms,
                    library=library, cover_names=cover_names)

    # Records pair with archive items by `pos`, the item's index in the
    # archive, which every archive_plan.plan_archive record now carries. Pairing by id
    # broke whenever the plan left a record out (a refusal): the next item
    # sharing that id — or carrying none — consumed the wrong record. A plan
    # staged before `pos` existed falls back to the old pairing, one deque per
    # archive-local id, so a repeated id still pairs in order.
    plan_records = [rec for rec in plan.get("items") or [] if isinstance(rec, dict)]
    if plan_records and all(type(rec.get("pos")) is int for rec in plan_records):
        run.by_pos = {}
        for rec in plan_records:
            run.by_pos.setdefault(rec["pos"], rec)
    for rec in plan_records:
        run.planned.setdefault(archive_plan._ref_key(rec.get("ref")), deque()).append(rec)

    # The only way this import writes a `locations` row (see the resolver).
    run.get_location_id = _location_resolver(db, library["locations"],
                                             run.location_cache)

    # The same pre-scan archive_plan.plan_archive ran, so apply refuses exactly what the
    # user was shown — and refuses it before the location and tag caches
    # write anything on that record's behalf.
    run.refused_refs = archive_plan._aliased_collisions(library)

    # Scope per tag name, from the archive's own top-level list. A value the
    # importer does not recognise imports as global rather than refusing the
    # tag: the scope is advisory, so a wrong one is not worth losing the tag
    # over. The key passed to _get_or_create_by_name below is the literal
    # written here, never a key read from the archive — that dict is
    # interpolated into the INSERT's column list.
    for tag in library.get("tags") or []:
        if not isinstance(tag, dict):
            continue
        name = tag.get("name")
        name = name.strip() if isinstance(name, str) else ""
        if not name:
            continue
        raw_scope = tag.get("media_type")
        if not isinstance(raw_scope, str):
            continue  # advisory scope: a non-text one imports as global
        scope = config.canonical_media_type(raw_scope.strip())
        if scope in config.MEDIA_TYPES:
            run.tag_scopes[name.casefold()] = scope

    # Seed get-or-create caches from the top-level lists first, so a
    # genuinely-new tag/borrower exists even if no item references it — but
    # only when the selection actually applies item work. With both creates
    # and updates switched off, apply must leave the database exactly as it
    # found it. Every name below is read and created in this household only,
    # and the name keys are per household (Households 1b), so no name can
    # raise mid-record (G85).
    #
    # Locations are seeded here only when no archive item or copy names them
    # or any node below them: an unreferenced shelf is still carried, parents
    # first. Every referenced node is resolved on demand, from an accepted
    # create or update, so a node only a refused, skipped, deselected or
    # restored record uses is never written. Seeding an unreferenced node can
    # create a referenced ancestor; that ancestor is made for the standalone
    # node, not on any item's behalf.
    item_work = sel["include_creates"] or sel["include_updates"]
    # The write lock comes first, above the registry snapshot and every
    # other read the records are judged on (G18): a platform deleted in
    # Settings between this snapshot and a record's insert would otherwise
    # be acted on blind. A caller with its own transaction open owns it and
    # its lock, so it is reused and never committed here; the routes reach
    # this on a fresh `get_db()`, whose scope setup has committed, so they
    # always take the lock. With both item toggles off no record writes, and
    # the snapshot (still needed to report refusals) is taken without it —
    # unless a non-empty `valuation_history` is selected: that section writes
    # inside a savepoint, which needs this outer transaction (G16), so the
    # valuation-only apply takes the lock here too rather than at its first
    # INSERT.
    vh_can_write = bool(library.get("valuation_history")) and sel["valuation_history"]
    if (item_work or vh_can_write) and not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    # Item work lands personal fields and reading history on the scope user,
    # the importer or the reader they read as (`user_reads.user_id`,
    # `items_personal`). A user deleted since
    # auth answers as an expired session here, once, under the lock and
    # before any write: inside the record loop the per-record `except
    # Exception` would report it as a record error and commit the rest
    # (codex-B1, as `items_csv.import_csv`). Here, not in the plan, so a
    # preview stays read-only; `merge_archive` reaches it through this call.
    if item_work:
        scope_person = household.scope_user(db)
        if scope_person is not None:
            live_user.require_live_user(db, scope_person)
    run.known_platforms = set(get_game_platforms(db))
    run.archived_platforms = {p["slug"]: p for p in library.get("game_platforms") or []}
    run.platform = partial(archive_plan._platform_decision, known=run.known_platforms,
                           archived=run.archived_platforms, may_create=may_create_platforms)

    if item_work:
        referenced = archive_plan._referenced_locations(
            library, {entry["name"]: entry for entry in library["locations"]}
        ) - series_defaults.locations_to_import(db, library)
        for loc in library["locations"]:
            if loc["name"] not in referenced:
                run.get_location_id(loc["name"])
        for tag in library.get("tags") or []:
            run.get_tag_id(tag.get("name"))
        for b in library.get("borrowers") or []:
            run.get_borrower_id(b.get("name"))
        _merge_series(db, library.get("series") or [], run.get_tag_id,
                      {loc["name"] for loc in library["locations"]}, run.get_location_id)

    # Highest item id that predates this import, snapshotted once. SQLite
    # hands new rows ids above the current maximum, so this cleanly separates
    # "was already here" from "this import created it" — see the dedupe
    # lookups below. The physical table, for the reason archive_plan.plan_archive gives:
    # the same statement text, so one allowlist entry covers both.
    run.pre_import_max_id = db.execute(
        "SELECT COALESCE(MAX(id), 0) AS m FROM items"
    ).fetchone()["m"]
    run.paired = archive_plan._paired(db, library, run.refused_refs, run.platform, mode=mode,
                                      max_id=run.pre_import_max_id)

    # Each record runs in its own savepoint, so one that raises after its
    # first write leaves nothing — no row, no cache entry, no counter, no
    # warning — and reports one error. With both item toggles off no record
    # can write (every create, restore and update returns at the deselection
    # checks, and a skip writes nothing), so none takes a savepoint. A
    # savepoint that cannot be rolled back aborts the import instead
    # (ArchiveSavepointError is re-raised, never reported).
    for pos, item in enumerate(library.get("items") or []):
        archive_id = item.get("id")
        try:
            if item_work:
                with run.savepoint("archive_record"):
                    landed = _apply_record(run, pos, item)
            else:
                landed = _apply_record(run, pos, item)
        except archive_format.ArchiveSavepointError:
            raise
        except Exception as e:
            run.errors.append(archive_messages.record(archive_id, archive_messages.refusal(e, item), archive_messages.title_of(item)))
            continue
        # After RELEASE, never inside the savepoint: a record that rolled
        # back leaves no id_map entry and no cover file for the id SQLite
        # hands out again.
        _land(run, landed, item)

    # reads / checkouts: newly created items only — attaching them to
    # matched items would duplicate history on every re-import.
    archive_history._merge_reads(run)
    archive_history._merge_checkouts(run)
    archive_borrowed.merge_borrowings(run)
    archive_history._merge_valuation_history(run)

    return {
        "imported": run.imported,
        "restored": run.restored_count,
        "trashed": run.trashed,
        "updated": run.updated,
        "skipped": run.skipped,
        "errors": run.errors[:20],
        "error_count": len(run.errors),
        **archive_plan._set_aside_report(run.set_aside),
        "covers_installed": run.covers_installed,
        "format": archive_format.FORMAT_NAME,
        "covers_replaced": run.covers_replaced,
        "drifted": run.drifted,
        "deselected": run.deselected,
    }


def _apply_record(run: ImportRun, pos: int, item: dict) -> _Landed | None:
    """Pair, judge and apply one archive item — the import's record boundary.

    Everything a record writes happens in here or in the verdict function it
    dispatches to, except its `id_map` entry and its cover, which the verdict
    returns as a `_Landed` for `_land` to write once this has returned.
    Every early return gives `None`. `apply_plan` runs this inside the
    record's savepoint and catches what it raises into `errors`.
    """
    db = run.db
    archive_id = item.get("id")
    title = (item.get("title") or "").strip()
    if not title:
        run.errors.append(archive_messages.record(archive_id, archive_messages.missing_title()))
        return

    # Above the plan lookup: archive_plan.plan_archive left this record out of
    # `items` on purpose, so finding no plan record for it is not
    # drift and must not be counted as such.
    if archive_plan._ref_key(archive_id) in run.refused_refs:
        run.errors.append(archive_messages.record(
            archive_id, run.refused_refs[archive_plan._ref_key(archive_id)], title))
        return
    # Also above it, for the same reason: plan refused this record.
    bad_value = archive_values.refused(item)
    if bad_value:
        run.errors.append(archive_messages.record(archive_id, bad_value, title))
        return

    if run.by_pos is not None:
        record = run.by_pos.get(pos)
        # Still the item the plan was made for: a record whose id
        # disagrees with the item at its position is not this item's.
        if record is not None and archive_plan._ref_key(record.get("ref")) != archive_plan._ref_key(archive_id):
            record = None
    else:
        queue = run.planned.get(archive_plan._ref_key(archive_id))
        record = queue.popleft() if queue else None

    # A provider value (the exporting instance's own items.isbn), not
    # something the user is typing here — pre-cleaned per #54 rather
    # than refused: a bad check digit (or, on an older export, an ABS
    # ASIN that predates the audiobookshelf.py pre-clean) is dropped
    # and recorded in `errors`, but the row is still imported. G27:
    # a "recovery" that silently drops a row over one bad field is
    # the trap an archive restore must not fall into.
    raw_isbn = (item.get("isbn") or "").strip() or None
    isbn_pair = isbn_svc.canonical_isbn_pair(raw_isbn) if raw_isbn else None
    isbn_val = isbn_pair[0] if isbn_pair else None
    # Same provider-value treatment for the ASIN (G72): a malformed
    # one is dropped and reported, the row is still imported. Cleaned
    # here, before the item's first write (G85).
    raw_asin, asin_val = archive_plan._archive_asin(item)
    media, item_tag_names = archive_plan._item_media_and_tags(item)

    # Re-classify now and compare against what the user reviewed. The
    # DB can change between plan and apply; anything that moved is
    # left alone rather than acted on under a stale verdict.
    verdict, _basis, twin, _deleted, _in_trash, aside = archive_match._classify(
        db, item, isbn_val=isbn_val, media=media, mode=run.mode,
        max_id=run.pre_import_max_id, paired=run.paired, pos=pos)
    existing = twin if verdict in ("skip", "update") else None
    if record is None:
        # No plan record for this item. If its platform refuses it,
        # that is the refusal the preview already showed (archive_plan.plan_archive
        # left it out of `items` for that reason), so report it as
        # such. Anything else means the plan and the archive have come
        # apart — drift, rather than acting on something the user
        # never saw.
        if verdict in ("create", "update"):
            action, _slug, reason = run.platform(item)
            if action == "refused":
                run.errors.append(archive_messages.record(archive_id, reason, title))
                return
        run.drifted += 1
        return
    # A plan staged before records carried `twin` is compared by verdict only.
    twin_id = twin["id"] if twin is not None else None
    if verdict != record.get("verdict") or record.get("twin", twin_id) != twin_id:
        run.drifted += 1
        return

    # A restore brings back an item the library does not show today,
    # exactly as a create does, so the same toggle governs both.
    if verdict in ("create", "restore") and not run.sel["include_creates"]:
        run.deselected["creates"] += 1
        return
    if verdict == "update" and not run.sel["include_updates"]:
        run.deselected["updates"] += 1
        return

    # The platform decision, for the two verdicts that write the
    # incoming platform and only once the record is known to be
    # selected — so a skipped, restored or deselected record neither
    # refuses nor registers anything. A refusal is final here, before
    # any write. A registration waits for the record's last preflight
    # step (create path below; `_apply_item_update` for an update), so
    # a record refused for another reason registers nothing either.
    provision_platform = None
    if verdict in ("create", "update"):
        action, slug, reason = run.platform(item)
        if action == "refused":
            run.errors.append(archive_messages.record(archive_id, reason, title))
            return
        if action == "create":
            provision_platform = partial(
                _provision_platform, db, run.archived_platforms[slug],
                run.known_platforms)

    item_norm = archive_plan._normalized_item(item, title, isbn_pair, asin_val, media)

    loc_name = item.get("location")
    cover_arcname = item.get("cover")
    has_cover_entry = bool(cover_arcname) and cover_arcname in run.cover_names

    if verdict == "skip":
        run.skipped += 1
        if aside:
            run.set_aside.append((title, aside))
        return

    if verdict == "restore":
        return _apply_restore(run, twin, item_norm, item_tag_names,
                              cover_arcname, has_cover_entry)

    # Nothing is lost when the matched item already holds the same text.
    refused = item_norm["refused_isbn"]
    if refused and (not existing or (existing["isbn"] or "").strip() != refused):
        run.errors.append(archive_messages.record(
            archive_id, archive_messages.without_isbn(refused), title))
    for line in [archive_messages.without_asin(raw_asin)] * bool(raw_asin and asin_val is None) + item_norm["left_out"]:
        run.errors.append(archive_messages.record(archive_id, line, title))
    if reading.in_future(item.get("date_finished")):
        run.errors.append(archive_messages.record(
            archive_id, archive_messages.without_finish_date(), title))
        run.finish_reported.add(archive_plan._ref_key(archive_id))

    if existing:
        return _apply_update(run, existing, item_norm, item_tag_names, loc_name,
                             cover_arcname, has_cover_entry, provision_platform)
    return _apply_create(run, item, archive_id, title, item_norm, item_tag_names,
                         loc_name, cover_arcname, has_cover_entry,
                         provision_platform)


def _apply_restore(run: ImportRun, twin, item_norm: dict, item_tag_names,
                   cover_arcname, has_cover_entry: bool) -> _Landed | None:
    """The `restore` verdict: bring a trashed local twin back from Trash."""
    db = run.db
    twin_id = twin["id"]
    # Checked before the first write (G85): the ownership intent
    # is the only part of the record a restore acts on.
    intent, wishlisted = item_write.restore_intent({
        "owned": item_norm["owned"],
        "wishlisted": item_norm["wishlisted"],
    })
    if not item_write.restore_item(db, twin_id):
        # The row stopped being trashed since the classification
        # (G18) — nothing was written, and this is drift.
        run.drifted += 1
        return None
    # Only ever toward owned (G100), exactly as a restore through
    # insert_item. The row's other fields stay as the user left
    # them, in both modes.
    item_write.apply_restored_ownership(db, twin_id, intent, wishlisted,
                                        joins=series_defaults.NOT_A_JOIN)
    for tag_name in item_tag_names:
        tag_id = run.get_tag_id(tag_name)
        if tag_id:
            db.execute(
                "INSERT OR IGNORE INTO item_tags (item_id, tag_id) VALUES (?, ?)",
                (twin_id, tag_id),
            )
    # Not entered in id_map and no `_import_copies`: a restored
    # row kept its own copies, reads and loans through the
    # trash, so attaching the archive's would double them (G27 —
    # the archive is not an undo). The reasons are spelled out on
    # the create path's backstop below.
    run.restored_count += 1
    cover = None
    if has_cover_entry:
        if not run.sel["covers"]:
            run.deselected["covers"] += 1
        elif twin["cover_path"]:
            pass  # the user's own cover survives the re-import
        else:
            cover = _CoverStep(twin_id, cover_arcname, "covers_installed")
    return _Landed(cover=cover)


def _apply_update(run: ImportRun, existing, item_norm: dict, item_tag_names,
                  loc_name, cover_arcname, has_cover_entry: bool,
                  provision_platform) -> _Landed:
    """The `update` verdict: refresh a matched local item."""
    db = run.db
    real_id = existing["id"]

    # The location is passed by name, not pre-resolved: a matched
    # item that already has one keeps it, and the archive's is not
    # created as a side effect of ignoring it. B1.
    _apply_item_update(db, real_id, item_norm, loc_name,
                       run.get_location_id, provision_platform,
                       same_title=run.paired.same_title(item_norm))
    for tag_name in item_tag_names:
        tag_id = run.get_tag_id(tag_name)
        if tag_id:
            db.execute(
                "INSERT OR IGNORE INTO item_tags (item_id, tag_id) VALUES (?, ?)",
                (real_id, tag_id),
            )
    run.updated += 1

    # v1 replaced the local cover on every matched item, which
    # destroyed hand-picked covers unrecoverably. Now the archive
    # cover fills a gap by default and overwrites only on the
    # explicit opt-in (design decision 4).
    cover = None
    if has_cover_entry:
        replacing = archive_plan._has_local_cover(real_id)
        # `covers` gates filling a gap; `replace_covers`
        # independently gates overwriting. Declining to overwrite
        # isn't "deselected" work — it's the default.
        wanted = run.sel["replace_covers"] if replacing else run.sel["covers"]
        if not wanted:
            if not replacing:
                run.deselected["covers"] += 1
        else:
            cover = _CoverStep(real_id, cover_arcname,
                               "covers_replaced" if replacing else "covers_installed")
    return _Landed(cover=cover)


def _apply_create(run: ImportRun, item: dict, archive_id, title: str,
                  item_norm: dict, item_tag_names, loc_name, cover_arcname,
                  has_cover_entry: bool, provision_platform) -> _Landed:
    """The `create` verdict: insert the archive item as a new local row."""
    db = run.db
    # Validated before *anything* is written for this item —
    # before the location get-or-create, before insert_item,
    # before the tags. Two jobs, two mechanisms (G85): the
    # preflight is what lets the preview name a refusal before
    # the user applies, because archive_plan.plan_archive runs
    # the same checks; the record's savepoint is what makes a
    # write failure no check predicted leave nothing behind.
    # Dropping the preflight would not leave a half-row, but the
    # preview would offer `create` for records apply refuses.
    #
    # The copies of a *matched* item are deliberately not validated: it keeps
    # its own, so a bad array must not cost it the metadata update.
    #
    # The copies, the contents, the rating, the visibility and every check the
    # insert funnel makes, in one place archive_plan.plan_archive shares: a record
    # the funnel would refuse registers no platform and writes no location (G85).
    pre = archive_plan._record_preflight(db, "create", item_norm)
    planned_copies = pre["copies"]
    visibility = pre["visibility"]
    fields = pre["fields"]
    # The record's own Trash state, judged with its copies' —
    # before the first write, like everything else here (G85).
    trash_stamp = archive_reader._valid_deleted_at(item.get("deleted_at"))
    if trash_stamp == archive_reader.DELETED_NOW:
        run.errors.append(archive_messages.record(
            archive_id, archive_messages.trashed_now(item.get("deleted_at")), title))
    for copy in planned_copies or []:
        if copy["deleted_at"] == archive_reader.DELETED_NOW:
            run.errors.append(archive_messages.record(
                archive_id, archive_messages.copy_trashed_now(copy["copy_number"]), title))
    # Every refusal above has passed, so the record will reach its
    # first write: register its platform now, and not before.
    if provision_platform is not None:
        provision_platform()

    fields["location_id"] = run.get_location_id(loc_name)
    updated_at = fields["updated_at"]
    # lastrowid is read inside the `with get_db()` block, on the
    # connection that did the insert (G16) — insert_item() keeps
    # that property, which a helper taking its own connection
    # would not.
    # A record in its source's Trash never restores a local row:
    # `archive_match._classify` has already found no trashed twin, so a refusal
    # here is a race, and it lands in `errors` like any other.
    real_id = insert_item(db, fields,
                          restore_trashed=trash_stamp is None, shelf_is_chosen=False,
                          joins=series_defaults.NOT_A_JOIN)
    # Read the restore flag BEFORE real_id goes anywhere that
    # could normalise it — `ItemId` loses the flag through int().
    restored = was_restored(real_id)
    # A restored row is treated as the `update` verdict treats an
    # existing row, minus the field overwrite: it is NOT newly
    # created, so it must not enter id_map. The history loops
    # below attach the archive's reads and checkouts to
    # "newly created items only", and a restored row kept its own
    # through the trash — mapping it would double an open loan,
    # which T13's lent-out badge would then count (claude-R6).
    # The entry is returned, not written: `_land` maps it once the
    # record has returned, so a record that raises past this point
    # leaves no entry for the id SQLite may hand out again.
    id_entry = None
    if archive_id is not None and not restored:
        id_entry = (archive_plan._ref_key(archive_id), real_id)

    # `insert_item` always writes `household` (`visibility` is
    # managed on insert), so a private record is tightened
    # through the update funnel now — inside the import's one
    # transaction, so no other connection ever reads the row as
    # visible — and before its tags, copies, cover and Trash
    # stamp. A row the funnel restored keeps its own visibility,
    # as a restore keeps everything.
    if visibility == "private" and not restored:
        update_item_fields(db, real_id, {"visibility": "private"})
        # The funnel stamps `updated_at` to now; put the record's
        # own value back so a private item round-trips as
        # faithfully as a visible one.
        db.execute(
            "UPDATE items SET updated_at = ? WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (updated_at, real_id),
        )

    # item_tag_names is already NOCASE-deduped, so two archive
    # spellings of one tag cannot raise on the primary key here.
    for tag_name in item_tag_names:
        tag_id = run.get_tag_id(tag_name)
        if tag_id:
            db.execute(
                "INSERT OR IGNORE INTO item_tags (item_id, tag_id) VALUES (?, ?)",
                (real_id, tag_id),
            )
    # An archive with no `copies` key at all — every archive taken
    # before 0.38.0 — leaves this a no-op and imports exactly as
    # insert_item left it: an owned item has one primary copy at
    # `location`, an unowned one has none. The branch is reached
    # by absence, never by an empty list.
    # Skipped on a restored row. Its copies came back with it —
    # trashing an item writes nothing to them — so `_import_copies`
    # would either collide reconciling into a primary the row
    # already has, or, on an archive whose record carries
    # `copies: []`, run `delete_copies_for_item` and destroy them.
    if not restored:
        _import_copies(db, real_id, planned_copies, run.get_location_id,
                       run.errors, archive_id, title)
        item_contents.import_archived(db, real_id, pre["contents"])
    # The race backstop: `archive_match._classify` found no trashed twin, but
    # one appeared before the insert and the funnel restored it.
    # Counted as what it is, not as an import.
    if restored:
        run.restored_count += 1
    elif trash_stamp is not None:
        # Last, because `trash_copy` above needs a live item. It
        # still gets its id_map entry: it is newly created, so its
        # reads and loans come with it.
        item_write.trash_item(
            db, real_id,
            at=None if trash_stamp == archive_reader.DELETED_NOW else trash_stamp,
        )
        run.trashed += 1
    else:
        run.imported += 1

    cover = None
    if has_cover_entry:
        if not run.sel["covers"]:
            run.deselected["covers"] += 1
        elif restored and db.execute(
            "SELECT cover_path FROM items_live WHERE id = ?",
            (real_id,),
        ).fetchone()["cover_path"]:
            # The user's own cover survives the re-import. Read
            # on `db`, NOT through restore_report.keeps_stored_cover:
            # that opens its own connection, and apply_plan runs
            # the whole import as one transaction here — a second
            # connection cannot see this restore yet, would read
            # the row as still trashed, and would answer False.
            pass
        else:
            cover = _CoverStep(real_id, cover_arcname, "covers_installed")
    return _Landed(id_entry=id_entry, cover=cover)


def merge_archive(db, reader: archive_reader.ArchiveReader, mode: str = "skip",
                  replace_covers: bool = False, *,
                  may_create_platforms: bool = False) -> dict:
    """Install a validated archive's library.json into this instance.

    The one-shot composition of the two halves: plan everything, then apply
    everything. Kept for the legacy `POST /api/import/archive` endpoint and
    for scriptability.

    Dedupe key is (isbn, media_type), then (upc, media_type) against a live
    item; ISBN-less items are paired by title (`archive_pairs`). `mode="skip"` (default) skips
    matches; `mode="update"` refreshes metadata on the matched item.
    locations/tags/borrowers/series are get-or-create by NOCASE name and
    never overwritten; a borrower name matches only a row linked to no
    account (`_get_or_create_borrower`). reads/checkouts install only for newly created
    items. valuation_history installs only into an empty table.

    Covers changed in 0.7.0: an archive cover is installed only onto an item
    with no local cover unless `replace_covers=True`. Replacements are folded
    into `covers_installed` here so the v1 report shape — and the scripts
    reading it — are unaffected; the plan/apply endpoints report them
    separately.
    """
    if mode not in ("skip", "update"):
        mode = "skip"
    plan = archive_plan.plan_archive(db, reader, mode=mode,
                        may_create_platforms=may_create_platforms)
    report = apply_plan(db, reader, plan, {"replace_covers": replace_covers},
                        may_create_platforms=may_create_platforms)
    return {
        "imported": report["imported"],
        "restored": report["restored"],
        "trashed": report["trashed"],
        "updated": report["updated"],
        "skipped": report["skipped"],
        "errors": report["errors"],
        "set_aside": report["set_aside"],
        "set_aside_count": report["set_aside_count"],
        "covers_installed": report["covers_installed"] + report["covers_replaced"],
        "format": report["format"],
    }
