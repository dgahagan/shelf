"""The CSV import's rows: one row's work, and the savepoint it runs in.

Split out of `app/routers/items_csv.py` to keep that route under its line cap
in `tests/test_module_sizes.py`. The route keeps the loop: for each row it
runs `import_row` inside `row_savepoint`, and only after the savepoint is
released does it publish the row's `RowOutcome` (its count, its in-file key,
its cover and link hand-offs, its `dropped` entries). A row that raises is
rolled back whole and leaves only its error (G85). The route imports this
module and calls through it (`csv_import.import_row(...)`) so tests can
patch; the code here calls the write funnels through their modules for the
same reason (G37).
"""

from collections.abc import Callable, Iterable, Iterator
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from dataclasses import dataclass, field

from app.services import csv_cells, digitization
from app.services import isbn as isbn_svc
from app.services import item_copies, item_write, locations, reading_imports, series_names
from app.services import tags as tags_svc
from app.services.item_write import update_item_fields, validate_item_fields

# The longest title, authors, publisher, series name or tags cell a row may
# carry; a longer one is that row's error.
_CSV_MAX_TEXT = 1000

# LibraryThing columns that land on a new item's copy (normalize_librarything's
# `copy`), and are reported as `existing_item` on any other row.
LT_ACQUISITION_COLUMNS = (
    "acquired", "date_acquired", "from_where", "purchase_price", "condition",
)


def rows_deleted_last(rows: Iterable[dict], *,
                      generic: bool) -> Iterator[tuple[int, dict]]:
    """Yield `(row_number, row)`, the rows marked deleted after all the others.

    A deleted row is an item as it was when it was thrown away. Read first, it
    could claim the title or the in-file key its live twin needs. Numbers stay
    the file's own, from 2. Only the generic format has a `deleted` column;
    every other format keeps its order. Deleted rows are the only ones held in
    memory, and a `csv.Error` from `rows` passes through to the caller.
    """
    held = []
    for number, row in enumerate(rows, start=2):
        # Unescaped and parsed as `import_row` will, so the two cannot disagree.
        if generic and reading_imports._parse_flag(
                csv_cells.unescape(row.get("deleted"))):
            held.append((number, row))
        else:
            yield number, row
    yield from held


def resolve_state(norm: dict, to_read_wishlist: bool,
                  tracker: bool) -> tuple[bool, bool, bool, bool]:
    """Resolve a row's (owned, wishlisted) once, and whether it states each.

    `owned` comes from the normaliser untouched. A generic row with no
    `owned` value is one of two things: a 0.41.1-era export, where
    `wishlisted=1` meant not owned, or any other file, where the historical
    default is owned (applied on insert; an update leaves the row alone).

    `wishlisted`, in order: an owned row is never on the wishlist (the funnel
    would refuse the pair, and an import must not fail a row that only says
    "I have it" — G96); else the file's own `wishlisted` column; else the
    to-read option. A present `wishlisted=0` is honoured, not replaced by the
    option (G87).
    """
    owned = norm["owned"]
    column_wish = norm["wishlisted"]
    if owned is None and column_wish:
        owned = False
    owned_given = owned is not None
    if owned is None:
        owned = True

    if owned:
        wishlisted = False
    elif column_wish is not None:
        wishlisted = column_wish
    else:
        wishlisted = to_read_wishlist and norm["reading_status"] == "want_to_read"

    # A reading-tracker row states both flags. A generic row states
    # `wishlisted` only through its column, or by being owned (rule 1).
    wishlisted_given = tracker or column_wish is not None or (owned_given and owned)
    return owned, wishlisted, owned_given, wishlisted_given


# Audiobook fields an import writes on insert, and in update mode only into
# an empty column (see update_from_row).
FILL_EMPTY = ("subtitle", "narrator", "duration_mins", "description", "asin")


def match_audiobook(db, asin: str, title: str, authors: str | None):
    """Find the audiobook an Audible export row describes: `(hit, rung)`.

    The ASIN rung first, then title and authors against audiobooks that hold
    no ASIN yet (an Audiobookshelf row often has an ISBN and, until its next
    sync, no ASIN). `rung` is "asin" or "title"; `(None, None)` on a miss.

    Both reads use the physical table and order a live row first: the ASIN
    rung must find a trashed twin so the route restores it (G107, "find the
    row the view hides"), and the title rung follows the existing title
    rung's "live wins" rule. Neither has a UNIQUE constraint behind it.
    """
    hit = db.execute(
        "SELECT id, deleted_at FROM items WHERE asin = ? AND media_type = 'audiobook' "
        "AND household_id = (SELECT household_id FROM temp._scope) ORDER BY deleted_at IS NOT NULL, id LIMIT 1",
        (asin,),
    ).fetchone()
    if hit:
        return hit, "asin"
    hit = db.execute(
        "SELECT id, deleted_at FROM items WHERE "
        "TRIM(title) = TRIM(?) COLLATE NOCASE AND "
        "TRIM(COALESCE(authors, '')) = TRIM(?) COLLATE NOCASE AND "
        "media_type = 'audiobook' AND asin IS NULL "
        "AND household_id = (SELECT household_id FROM temp._scope) ORDER BY deleted_at IS NOT NULL, id LIMIT 1",
        (title, authors or ""),
    ).fetchone()
    return (hit, "title") if hit else (None, None)


def update_from_row(db, item_id: int, row: dict, *, generic: bool = False,
                    location_id: int | None = None, twins: bool = False):
    """Update an existing item from CSV row data (non-empty fields only).

    Generic rows also carry the parsed round-trip fields (#145): each applies
    only when the normalizer produced a value, so an empty cell is no opinion.
    `estimated_value` is never applied here — the valuation route owns it.
    A generic row whose year is the year of the stored full date leaves that
    date alone: Shelf's own export writes the date, and the parsed year is
    only its year. With `twins` (the row matched by title, and another item has
    the same title and author) no year replaces a stored full date: the row may
    be the other item's. For the same reason such a row writes no disc format,
    not even into an empty one: a DVD and a Blu-ray of one film are exactly
    such a pair, and the file has no barcode to tell them apart. Nor does it
    write a digitization state or note: they say what was done with one of the
    two items, and the file cannot say which. Otherwise each of those two
    applies on its own, so a state with a blank note keeps the stored note.
    The `FILL_EMPTY` audiobook fields apply to every format, and only into a
    column the existing row leaves empty.
    `location_id` reaches `sync_primary_location` through the seam, which
    moves the primary copy, or creates the first one if the item is owned, and
    leaves the others. The caller writes the row's `owned` first, so the item
    already has the ownership the row states. Nothing here removes a copy
    first, so G96's ordering does not arise.
    """
    field_map = {
        "authors": "authors", "author": "authors",
        "publisher": "publisher",
        "series_name": "series_name", "series": "series_name",
    }
    updates = {}
    for csv_key, db_key in field_map.items():
        val = (row.get(csv_key) or "").strip()
        if val and db_key not in updates:
            updates[db_key] = val
    # Parsed by the normalizer: an int, or None for "no opinion" (blank, 0 or
    # unreadable), which leaves the stored value alone.
    for key in ("publish_year", "page_count"):
        if row.get(key) is not None:
            updates[key] = row[key]
    if generic and row.get("publish_year") is not None:
        # Without this the bare year would replace a stored full date of the
        # same year, which is data loss. The caller's connection, so a row
        # restored in this transaction is already live (G112).
        stored = db.execute(
            "SELECT publish_year FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        stored_year = (reading_imports.full_date_year(str(stored["publish_year"]))
                       if stored is not None and stored["publish_year"] is not None else None)
        if stored_year is not None and (twins or stored_year == row["publish_year"]):
            del updates["publish_year"]
    # Fill-only fields (any format): written only where the row holds none,
    # because an Audiobookshelf-synced row's values come from the user's own
    # files and an import must not overwrite them.
    fill = {k: row[k] for k in FILL_EMPTY if row.get(k) not in (None, "")}
    if fill:
        current = db.execute(
            f"SELECT {', '.join(fill)} FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        for key, val in fill.items():
            if current is not None and current[key] in (None, ""):
                updates.setdefault(key, val)
    if generic:
        # Already parsed by normalize_generic — never through .strip() above.
        for key in ("language", "manual_value", "platform"):
            if row.get(key) is not None:
                updates[key] = row[key]
        if not twins:
            for key in ("disc_format", *digitization.COLUMNS):
                if row.get(key) is not None:
                    updates[key] = row[key]
        if row.get("series_position") is not None:
            updates["series_position"] = row["series_position"]
            updates["series_label"] = row.get("series_label")
        if location_id is not None:
            updates["location_id"] = location_id
    if updates:
        update_item_fields(db, item_id, updates)


def precheck_row(db, norm: dict, isbn_val: str | None, media: str) -> None:
    """Raise now what the funnel would raise later, before any write (G85).

    Runs only when the row carries a location or a platform: the location is
    created before the insert, and the update path applies the platform
    after `restore_item`. The row's savepoint would roll either write back
    on the later failure; this check gives the row the funnel's specific
    message before anything is written. Same exceptions and messages as the
    funnel.
    """
    fields = {}
    if norm.get("platform") is not None:
        fields["platform"] = norm["platform"]
    if norm.get("location"):
        fields["isbn"] = isbn_val
        fields["media_type"] = media
    if fields:
        validate_item_fields(db, fields)


class RowLocations:
    """One import's location lookups: check early, create late (G85).

    `check()` is read-only and runs before the row's first write, once a repeat
    or a deleted row that matches an item has been skipped;
    `ensure()` may write and is called only where the row is about to be
    written, so a skipped row creates no location. A row that fails later
    is rolled back by its savepoint, and `rewind` drops what it cached.
    Names are cached per request, and `created` lists each new name once, in
    order.

    The cache key is the stripped name, never a folded one. The database
    decides which names are the same: `find_by_path` and `resolve_or_create`
    compare with `COLLATE NOCASE`, which folds ASCII only, so `Office` and
    `office` are one location but `Straße` and `Strasse` are two. A cache that
    folds harder (`casefold()`) would hand the second name the first one's id
    and send a book to the wrong shelf (G194). A miss costs one lookup.
    """

    def __init__(self, db):
        self.db = db
        self._ids: dict[str, int] = {}
        self.created: list[str] = []

    def check(self, name: str) -> int | None:
        key = name.strip()
        if key in self._ids:
            return self._ids[key]
        found = locations.find_by_path(self.db, name)
        if found is None and " / " in name:
            raise locations.LocationError(f'location "{name}" not found')
        if found is not None:
            self._ids[key] = found
        return found

    def ensure(self, name: str) -> int:
        key = name.strip()
        if key not in self._ids:
            loc_id, created = locations.resolve_or_create(self.db, name)
            if created:
                self.created.append(name)
            self._ids[key] = loc_id
        return self._ids[key]

    def mark(self) -> tuple[int, int]:
        """The cache's state now, for `rewind`: two lengths. The cache is
        add-only and insertion-ordered, and `created` is append-only, so the
        entries past each length are exactly those added since."""
        return len(self._ids), len(self.created)

    def rewind(self, mark: tuple[int, int]) -> None:
        """Forget what was cached since `mark`, in place. A row's savepoint
        rolled back deletes the locations it created; without this the next
        row would be handed the id of a row that no longer exists (G85)."""
        n_ids, n_created = mark
        for key in list(self._ids)[n_ids:]:
            del self._ids[key]
        del self.created[n_created:]


class CsvSavepointError(RuntimeError):
    """A row's savepoint could not be taken, rolled back or released.

    Never a row error: the transaction's state is no longer known, so the
    route re-raises it and the whole import rolls back (as
    `archive_format.ArchiveSavepointError` does for the archive import).
    """


# A module literal, never file input: it is interpolated into the SQL.
_ROW_SAVEPOINT = "csv_row"


@contextmanager
def row_savepoint(db, locs: RowLocations):
    """Run one CSV row in `SAVEPOINT csv_row`: released if the body returns;
    rolled back, released and `locs` rewound if it raises, and the body's
    exception re-raised for the route to report as that row's error.

    Only inside an open transaction: with none, `RELEASE` commits (G16), and a
    later failure could no longer roll the import back. Any failure of the
    machinery itself — no transaction, or a `SAVEPOINT`, `ROLLBACK TO`,
    `RELEASE` or rewind that raises — is a `CsvSavepointError`, which aborts
    the import. Nothing here logs: the import holds the write lock (G3).

    Modelled on `archive_apply.ImportRun.savepoint` but not shared with it:
    that one lives on `ImportRun`, rewinds the archive's run state and raises
    the archive's error type, and changing `archive_apply.py` would put the
    archive import in this change's risk for no behaviour change. Revisit
    when a third importer needs a per-record savepoint.
    """
    name = _ROW_SAVEPOINT
    if not db.in_transaction:
        raise CsvSavepointError(
            f"savepoint {name} needs an open transaction (G16)")
    mark = locs.mark()
    try:
        db.execute(f"SAVEPOINT {name}")
    except Exception as e:
        raise CsvSavepointError(f"savepoint {name} not taken — {e}") from e
    try:
        yield
    except CsvSavepointError:
        raise  # the machinery already failed: abort, do not touch
    except Exception:
        try:
            db.execute(f"ROLLBACK TO {name}")
            db.execute(f"RELEASE {name}")
            locs.rewind(mark)
        except Exception as e:
            raise CsvSavepointError(
                f"savepoint {name} not rolled back — {e}") from e
        raise
    try:
        db.execute(f"RELEASE {name}")
    except Exception as e:
        raise CsvSavepointError(f"savepoint {name} not released — {e}") from e


# A row's one result; the route counts each row under exactly one of them.
RESULTS = ("imported", "skipped", "restored", "trashed")


@dataclass
class RowOutcome:
    """What one row did, staged for the route to publish after `RELEASE`.

    A row that raises returns no outcome, so none of this reaches the run:
    not its count, not its in-file key, not a cover or link hand-off for an
    id the rollback deleted, and not its `dropped` entries.
    """

    result: str = ""  # one of RESULTS
    # The key a repeat of this row later in the file is skipped on. The title
    # key carries a refused ISBN's text, so such a row does not shadow a
    # same-title row that has none.
    file_key: tuple | None = None
    # The item a title-matched row took: no later live row may match it.
    taken_id: int | None = None
    # (title, text) of a refused ISBN the row's item does not hold.
    refused_isbn: tuple[str, str] | None = None
    # (column, reason) pairs for the `dropped` report.
    drops: set = field(default_factory=set)
    # An existing audiobook this Audible row matched by title and stamped.
    matched_id: int | None = None
    # A row with an ISBN that created an item: the cover hand-off.
    new_item_id: int | None = None
    cover_hint: tuple[int, str] | None = None  # (id, audible-cli cover URL)
    # An Audible-format row with an ASIN and no cover URL (Libation).
    asin_row: int | None = None
    # An item an Audible-format row created, for auto_link.
    audible_created: int | None = None


def match_title(db, title: str, authors: str, media: str, refused: str | None,
                taken: AbstractSet[int]):
    """`(hit, twins, takes)` for an ISBN-less row: the item its title and author
    name, or None; whether another item answers to them; and whether the row
    takes the item it gets, so that no later live row of the file matches it.

    An item in `taken` is never the hit, but still counts as a twin.

    Only rows that *also* lack an ISBN match: a row with none should not
    collapse onto a different edition of the same title that does have one.
    `refused` is the text of an ISBN the validator refused, or None. An item
    saved before the validator can hold that same text, so such an item
    matches too, ahead of one with no ISBN. A live row wins over both; but if
    the item with the text is in Trash, the row does not take the live one,
    which is another book's and may have its own row in the file.
    Comparison is done in SQL so both sides go through the same collation.
    """
    rows = db.execute(
        "SELECT id, deleted_at, COALESCE(TRIM(isbn) = ?, 0) AS exact FROM items WHERE "
        "TRIM(title) = TRIM(?) COLLATE NOCASE AND "
        "TRIM(COALESCE(authors, '')) = TRIM(?) COLLATE NOCASE AND "
        "media_type = ? AND (isbn IS NULL OR isbn = '' OR TRIM(isbn) = ?) "
        "AND household_id = (SELECT household_id FROM temp._scope) "
        "ORDER BY deleted_at IS NOT NULL, exact DESC, id",
        (refused, title, authors, media, refused),
    ).fetchall()
    hit = next((r for r in rows if r["id"] not in taken), None)
    takes = hit is None or bool(hit["exact"]) or not any(r["exact"] for r in rows)
    return hit, len(rows) > 1, takes


def lost_isbn(db, item_id: int, title: str,
              refused: str | None) -> tuple[str, str] | None:
    """`(title, refused)` unless the row's item already holds that text. Read
    after any restore; an item the row put in Trash is new and holds none."""
    if not refused:
        return None
    held = db.execute("SELECT isbn FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if held is not None and (held["isbn"] or "").strip() == refused:
        return None
    return title, refused


def import_row(db, row: dict, *, normalize: Callable[[dict], dict], mode: str,
               to_read_wishlist: bool, source: str, locs: RowLocations,
               seen_in_file: AbstractSet[tuple], taken: AbstractSet[int],
               generic: bool, librarything: bool, audible: bool) -> RowOutcome:
    """Import one CSV row and return what it did, for the route to publish.

    Runs inside the route's `row_savepoint`. It reads `seen_in_file` and
    `taken` and never adds to them: the route adds `file_key` and `taken_id`
    only once the row's savepoint is released, so a failed row reserves nothing
    and a corrected duplicate later in the file still imports. A refusal raises
    `ValueError`, and the route prefixes the row number.

    `normalize` is the format's normalizer, looked up by the route at
    request time. `generic`, `librarything` and `audible` say which format
    the file is in, where the row's handling depends on it.
    """
    if generic:
        # Shelf's own export escapes formula-looking cells; undo it first,
        # since normalize and update_from_row both read the raw row.
        row = csv_cells.unescape_row(row)
    norm = normalize(row)
    out = RowOutcome(drops=set(norm.get("dropped") or []))
    # LibraryThing acquisition columns that held data on this row
    # — they land only on a newly created item's copy.
    acq_given = [
        c for c in LT_ACQUISITION_COLUMNS if (row.get(c) or "").strip()
    ] if librarything else []

    title = norm["title"]
    if not title:
        raise ValueError("missing title")
    if len(title) > _CSV_MAX_TEXT:
        raise ValueError(f"title too long (max {_CSV_MAX_TEXT} chars)")
    if norm["authors"] and len(norm["authors"]) > _CSV_MAX_TEXT:
        raise ValueError(f"authors too long (max {_CSV_MAX_TEXT} chars)")
    if norm["publisher"] and len(norm["publisher"]) > _CSV_MAX_TEXT:
        raise ValueError(f"publisher too long (max {_CSV_MAX_TEXT} chars)")
    if norm["series_name"] and len(norm["series_name"]) > _CSV_MAX_TEXT:
        raise ValueError(f"series_name too long (max {_CSV_MAX_TEXT} chars)")
    # Gate on the normalizer *emitting* a `tags` key, not on the
    # format. StoryGraph's export has its own `Tags` column that
    # normalize_storygraph never reads and never emits, and the
    # header lowercasing above means row["tags"] exists for a
    # StoryGraph row too — length-checking it unconditionally
    # would start failing rows a StoryGraph file used to import
    # fine, for a cell its normalizer never reads. Checking the
    # emitted key instead of the format also covers LibraryThing
    # and Libib, whose normalizers do read and emit tags.
    if "tags" in norm:
        # Check the raw cell the normalizer actually read: the
        # generic and Libib formats read `tags`, LibraryThing
        # reads `tags` or `your_tags` — check whichever is
        # present rather than tracking which alias each format
        # used.
        raw_tags = row.get("tags") or row.get("your_tags")
        if raw_tags and len(raw_tags) > _CSV_MAX_TEXT:
            raise ValueError(f"tags too long (max {_CSV_MAX_TEXT} chars)")

    isbn_val = norm["isbn"]
    isbn_pair = isbn_svc.canonical_isbn_pair(isbn_val) if isbn_val else None
    # Text that is not a valid ISBN: from here on the row is one with no ISBN.
    # The text only helps the title match, and is reported if it was lost.
    refused = None
    if isbn_val and isbn_pair is None:
        refused, isbn_val = isbn_val, None
    media = norm["media_type"]
    # Refuse now, with the row's own message, whatever a later write would
    # (G85): the location is created before the insert, and update mode
    # applies the platform after restore_item. The row's savepoint is the
    # guarantee behind this; the check is what names the reason.
    precheck_row(db, norm, isbn_val, media)

    owned, wishlisted, owned_given, wishlisted_given = resolve_state(
        norm, to_read_wishlist, tracker=not generic
    )

    # Check duplicate (within this file, then against the DB).
    #
    # ISBN is the strong key, but roughly 40% of a real library
    # has none — every video game and DVD, and any book catalogued
    # without one. Those rows used to get no duplicate check at
    # all, so re-importing Shelf's own export silently created a
    # second copy of each. Fall back to title+authors+media_type.
    #
    # The in-file and DB key is the row's canonical ISBN-13, not
    # the raw CSV value: every row the write funnel has written
    # since 0.28.0 stores the canonical ISBN-13 in `isbn`, but a
    # CSV row can carry the ISBN-10 form (or a hyphenated one) of
    # the same book, and a legacy row (never migrated) can still
    # hold an ISBN-10 in `isbn`. The DB lookup checks both the
    # canonical ISBN-13 and ISBN-10 against `isbn` so either form
    # on either side matches, instead of falling through to
    # insert_item and tripping the UNIQUE(isbn, media_type)
    # constraint. `isbn10` is None for a 979 ISBN; IN never
    # matches NULL, so no special case is needed.
    #
    # `isbn IN (?, ?)` can match two different rows (the ISBN-13
    # and ISBN-10 forms can each be held by a different item), and
    # the title/author fallback below is covered by no UNIQUE
    # constraint at all — so neither read may just take whatever
    # SQLite's unordered LIMIT 1 hands back. ORDER BY puts a live
    # row first when one exists; a trashed row is only acted on
    # when no live row matches (claude-R4, "live wins").
    authors_val = norm["authors"] or ""
    asin = norm.get("asin")
    title_hit = False
    twins = False  # another item, live or trashed, answers to the same title
    takes = False  # the item this row gets is closed to the file's later rows
    incoming_deleted = bool(norm.get("deleted"))  # only the generic format has one
    if asin:
        # An Audible export row: ASIN, then title against
        # audiobooks with no ASIN yet (match_audiobook).
        file_key = ("asin", asin, media)
        existing, rung = match_audiobook(db, asin, title, authors_val)
        title_hit = rung == "title"
    elif isbn_pair:
        isbn13, isbn10 = isbn_pair
        file_key = ("isbn", isbn13, media)
        existing = db.execute(
            "SELECT id, deleted_at FROM items WHERE media_type = ? "
            "AND isbn IN (?, ?) "
            "AND household_id = (SELECT household_id FROM temp._scope) ORDER BY deleted_at IS NOT NULL, id LIMIT 1",
            (media, isbn13, isbn10),
        ).fetchone()
    elif norm.get("upc"):
        # A disc or game with no ISBN (Libib's films, music and
        # games). Keyed on the EAN-13 storage form, which the
        # normalizer already produced (G130), so a 12-digit UPC-A
        # in the file matches the 13-digit value a scan stored.
        # Physical table for the same reason as the ISBN read: it
        # predicts idx_items_upc_type, UNIQUE(upc, media_type),
        # whose slot a trashed row still holds (G107).
        upc = norm["upc"]
        file_key = ("upc", upc, media)
        existing = db.execute(
            "SELECT id, deleted_at FROM items WHERE upc = ? AND media_type = ? "
            "AND household_id = (SELECT household_id FROM temp._scope) ORDER BY deleted_at IS NOT NULL, id LIMIT 1",
            (upc, media),
        ).fetchone()
    else:
        # `key` folds as the SQL does: ASCII letters only.
        file_key = ("title", series_names.key(title), series_names.key(authors_val), media, refused)
        # A deleted row ignores `taken`: its live twin took the item, and the
        # row must be skipped, not added to Trash.
        existing, twins, takes = match_title(
            db, title, authors_val, media, refused, frozenset() if incoming_deleted else taken)

    out.file_key = file_key
    if file_key in seen_in_file:
        out.result = "skipped"
        return out

    if existing and incoming_deleted:
        # In either mode, before any write. A live hit's details are newer
        # than the thrown-away row's; a trashed hit already agrees with the
        # file, and restoring it would undo the state the column carries.
        out.result = "skipped"
        return out

    # Read-only, and ahead of the row's first write (G85). A row skipped above
    # never uses its shelf; a deleted row that matched nothing is created on it.
    if norm.get("location"):
        locs.check(norm["location"])

    if title_hit:
        # The one field skip mode writes, so the next import matches
        # on the ASIN instead of the title. The row's savepoint takes
        # the stamp back if anything later in the row raises.
        item_write.update_item_fields(db, existing["id"], {"asin": asin})
        out.matched_id = existing["id"]

    if existing:
        out.taken_id = existing["id"] if takes else None
        # Update mode never touches copies: an existing item may
        # have several, and a flat row cannot say which one it
        # means. Its acquisition data is reported instead.
        out.drops.update((c, "existing_item") for c in acq_given)
        # A trashed hit is restored before anything else about
        # this row is decided. A later failure in the row rolls the
        # restore back with everything else: the row runs in its own
        # savepoint (G85), so it is never counted as an error and a
        # restore at once.
        if existing["deleted_at"] is not None:
            item_write.restore_item(db, existing["id"])
            out.result = "restored"
        # Only a live row gets here, so an import never trashes a
        # live hit (the safety property).
        if mode == "skip":
            # Restored or not, a skip-mode hit leaves the row's
            # own fields untouched — restore_item only clears
            # deleted_at. Do not also count a restored row as
            # `skipped`: something *did* happen to it.
            if existing["deleted_at"] is None:
                out.result = "skipped"
            else:
                out.refused_isbn = lost_isbn(db, existing["id"], title, refused)
            return out
        # mode == update: refresh metadata, and reading state
        # for reading-tracker imports — identical path for a
        # live hit and a just-restored one.
        # Each state flag changes only when this row says
        # something about it (G87) — a metadata-only CSV must not
        # flip a wishlisted or neither row to owned. Reading-
        # tracker rows always say both. COALESCE semantics for
        # reading_status / date_finished: only when present.
        state_fields = {}
        if owned_given:
            state_fields["owned"] = int(owned)
        if wishlisted_given:
            state_fields["wishlisted"] = wishlisted
        if norm["reading_status"] is not None:
            state_fields["reading_status"] = norm["reading_status"]
        if norm["date_finished"] is not None:
            state_fields["date_finished"] = norm["date_finished"]
        if state_fields:
            item_write.update_item_fields(db, existing["id"], state_fields)
        # After the state above: a location makes a first copy only for an
        # owned item, so the row's own ownership has to be settled by now.
        loc_id = locs.ensure(norm["location"]) if norm.get("location") else None
        update_from_row(
            db, existing["id"], norm,
            generic=generic, location_id=loc_id, twins=twins,
        )
        # Additive only — import never removes a tag. An absent
        # `tags` column and an empty `tags` cell are deliberately
        # the *same* answer here (contrast the owned/wishlisted
        # flags above, G87, where absence and presence-but-empty
        # differ): parse_tag_list already turns both into [],
        # so attach_tags on [] is a no-op either way — there is
        # no "clear the tags" state for a CSV row to express.
        if norm.get("tags"):
            tags_svc.attach_tags(db, existing["id"], norm["tags"])
        # R6: fill-only, and the NULL test lives in the write (G18).
        item_write.fill_personal_if_unset(db, existing["id"], "rating", norm["rating"])
        # Disjoint counts, in both modes: a restored row is
        # `restored` and nothing else. Counting it as `imported`
        # too made "Imported: 5, Restored: 1" unreadable — five
        # rows or six? — and disagreed with skip mode, which
        # already keeps them apart.
        if existing["deleted_at"] is None:
            out.result = "imported"
        out.refused_isbn = lost_isbn(db, existing["id"], title, refused)
        return out

    # Only keys with a value: a None would bypass the SCHEMA
    # default, and location_id=None would still call the seam.
    extra = {k: norm[k] for k in ("language", "platform", "disc_format",
                                  *digitization.COLUMNS, "manual_value",
                                  "estimated_value", *FILL_EMPTY)
             if norm.get(k) is not None}
    if norm.get("location"):
        # Created only now, after every pre-check passed (G85). A
        # trashed twin insert_item restores ignores location_id;
        # the location is still created and reported.
        extra["location_id"] = locs.ensure(norm["location"])
    new_id = item_write.insert_item(
        db,
        title=title,
        authors=norm["authors"],
        isbn=isbn_val,
        upc=norm.get("upc"),
        media_type=media,
        publisher=norm["publisher"],
        publish_year=norm["publish_year"],
        page_count=norm["page_count"],
        series_name=norm["series_name"],
        series_position=norm.get("series_position"),
        series_label=norm.get("series_label"),
        reading_status=norm["reading_status"],
        date_finished=norm["date_finished"],
        owned=int(owned),
        wishlisted=wishlisted,
        source=source,
        # No hit in the database: a row the file marks deleted
        # is created directly rather than resurrected, so a
        # trashed twin that this row's own dedup keys somehow
        # missed is refused, not restored, on this path.
        restore_trashed=not incoming_deleted,
        **extra,
    )
    out.taken_id = new_id if takes else None
    # New row, or a restored twin that may already be rated: fill-only.
    item_write.fill_personal_if_unset(db, new_id, "rating", norm["rating"])
    if norm.get("tags"):  # additive only — see the update path's comment
        tags_svc.attach_tags(db, new_id, norm["tags"])
    if incoming_deleted:
        # Trashed "now": a CSV row carries no deletion timestamp of its
        # own. A failure between the insert and this write rolls both
        # back with the row's savepoint (G85).
        item_write.trash_item(db, new_id)
        out.result = "trashed"
    else:
        if item_write.was_restored(new_id):
            # insert_item restored a trashed twin, which may
            # already have copies — same rule as a matched row.
            out.drops.update((c, "existing_item") for c in acq_given)
        elif norm.get("copy") and owned:
            # The new item's first copy, so it is the primary;
            # no location_id, so add_copy never writes back
            # through the location seam (G96). No BEGIN
            # IMMEDIATE (G18): the item was inserted a moment ago
            # on this connection, in this still-open write
            # transaction, so no other writer can see it, let
            # alone add a copy to it. Every value was parsed in
            # the normalizer, so file data cannot make this write
            # fail; and the copy lands in the item's own savepoint
            # (G118), so a copy that fails anyway takes the item
            # with it.
            item_copies.add_copy(db, new_id, norm["copy"])
        if audible:
            out.audible_created = new_id
        if isbn_val:
            out.new_item_id = new_id
        elif norm.get("cover_url") and not item_write.was_restored(new_id):
            out.cover_hint = (new_id, norm["cover_url"])
        elif (
            audible
            and norm.get("asin")
            and not item_write.was_restored(new_id)
        ):
            # Audible-format rows only: every one is an audiobook,
            # so the title-search-free hand-off is safe (G29).
            out.asin_row = new_id
        out.result = "imported"
    out.refused_isbn = lost_isbn(db, new_id, title, refused)
    return out
