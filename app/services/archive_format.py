"""Portable library archive — export/import between Shelf instances.

Format contract (version 3; versions 1 and 2 still read):

    manifest.json          {"format": "shelf-archive", "version": 3,
                            "exported_at": <ISO-8601 UTC>,
                            "app_version": <"X.Y.Z", "X.Y.Z+source" for a
                            source build, or null when unknown>,
                            ["library": <source library name>,]
                            "counts": {...}}
                           `library` is optional and display-only: absent
                           when the export had no household row (G87); a
                           reader ignores it for import.
    library.json            flat data — locations/tags by NAME, items keyed
                            by an archive-local id (not preserved on import).
                            Each `locations` entry is {name, label, parent,
                            sort_order}: `name` is the full path, `label` the
                            node's own name, `parent` the parent's full-path
                            `name` or null for a root. An entry with neither
                            `label` nor `parent` (v1/v2) is a root named by
                            its whole `name`. A top-level `game_platforms`
                            list carries [{slug, name, sort_order}]; absent
                            (v1/v2) is a different answer from `[]` (G87).
                            Each item carries a `visibility` key; absent
                            reads as `household`.
                            Each item carries a boolean `wishlisted` beside
                            `owned` (#125): membership of the wishlist list,
                            which is not a column on `items`. An archive
                            written before that key existed has it *absent*,
                            which means "derive it from owned"; a present
                            value belongs to the boolean contract and the
                            write funnel judges it. Absent and present-invalid
                            are deliberately different answers (G87).
                            An item with contents carries `contents`, a list
                            of {title, authors, pages} in order; absent means
                            none (0.184.0, no version bump).
                            A top-level `reads` list carries the exporter's
                            reads, {item_id, started_at, ended_at, outcome,
                            created_at, entries}, with no version bump. An older
                            archive's `reading_log` is read as finished reads
                            only when `reads` is empty (R7).
                            A shared finish also carries `shared`: 1; absent
                            means not shared. `session_key` is never exported.
                            `entries` (reading journal) is the read's journal
                            entries, oldest first, each {entered_on, progress,
                            progress_unit, kind, body, quote_ref, created_at}
                            (`journal.ARCHIVE_FIELDS`); absent and `[]` both
                            mean none. The reader coerces only top-level keys,
                            so `journal.attach_archived` validates each entry.
                            A top-level `borrowings` list carries what the
                            library borrowed, {item_id, lender, borrowed_on,
                            due_date, returned_on, created_at}; absent means
                            none (0.191.0, no version bump).
    covers/<item id>.jpg    copy of each exported item's cover, keyed by that
                            same archive-local id

Deliberately excluded: users, settings, share_links, scan_log, log_entries,
user_identities, api_tokens — credentials and instance-specific/operational data. A full-instance move is
the DB backup's job (see app/routers/settings.py).

Reading an archive goes through ArchiveReader (read_archive), which treats
the zip as hostile: it is admin-uploaded, but "admin uploaded it" is not a
guarantee the admin made it. T3 adds the merge importer on top.
"""
from app import household  # a constant read only: PERSONAL_ITEM_COLUMNS


FORMAT_NAME = "shelf-archive"
FORMAT_VERSION = 3


# G89: the coercion these columns pair with is archive_plan._create_fields.
# items columns included verbatim in library.json, in the order the plan
# lists them. Dropped: cover_path (replaced by "cover"), location_id
# (replaced by "location"), abs_id/abs_library_id (foreign keys into a
# different self-hosted instance; ABS re-sync recreates them). `asin` IS
# exported, unlike abs_id: it is an edition identifier that means the same
# thing on every instance, not a foreign key into one.
_ITEM_COLUMNS = (
    "title", "subtitle", "authors", "isbn", "isbn10", "upc", "asin",
    "media_type", "platform", "publisher", "publish_year", "page_count",
    "description", "series_name", "series_position", "narrator",
    "duration_mins", "source", "notes", "owned", "estimated_value",
    "manual_value", "value_updated_at", "hardcover_book_id", "hardcover_edition_id",
    "language", "cover_review_dismissed",
    # Board games (migrations 58-61). An absent key (an archive written
    # before them) imports as NULL, which all four columns allow.
    "bgg_id", "min_players", "max_players", "min_age",
    # Migration 63; absent in older archives, so NULL on import.
    "original_title",
    # Migration 64; absent in older archives, so NULL on import.
    "series_label",
    # Migration 132; absent in older archives, so NULL on import.
    "disc_format",
    # Migrations 133 and 134; absent in older archives, so NULL on import.
    "digitization", "digitization_note",
    # Migration 153; absent in older archives, so NULL on import.
    "piece_count",
    "created_at", "updated_at",
) + household.PERSONAL_ITEM_COLUMNS


# Fields carried for each item_copies row in library.json — exactly these,
# no more. id, item_id and location_id are internal/real-database and are
# deliberately not exported; "location" is the resolved name instead, the
# same denormalised-full-path convention as the item-level "location" key.
_COPY_FIELDS = (
    "copy_number", "location", "is_primary", "position_order", "condition",
    "acquired_date", "acquisition_source", "acquisition_price",
    "provenance", "notes", "copy_barcode",
    # Migrations 136-138; absent in older archives, which means the copy is here.
    "left_on", "left_reason", "left_note",
)
#: The subset of _COPY_FIELDS that reaches `.strip()` or a TEXT column. Checked
#: before the first write, because the import cannot roll one back — see
#: _validated_copies.
_COPY_TEXT_FIELDS = (
    "location", "condition", "acquired_date", "acquisition_source",
    "provenance", "notes", "copy_barcode", "left_on", "left_reason", "left_note",
)


_LIBRARY_KEYS = (
    "items", "locations", "tags", "borrowers", "series",
    "reads", "reading_log", "checkouts", "borrowings", "valuation_history",
)



class ArchiveSavepointError(RuntimeError):
    """A record or history savepoint could not be taken, released or rolled
    back. It aborts the whole import: the per-record handlers re-raise it
    rather than report it, so `get_db()` rolls everything back. Continuing
    after a rollback that may not have happened is worse than a 500. Never an
    `ArchiveError`, which the routes turn into a message on a request they
    then commit."""


class ArchiveError(Exception):
    """An archive that cannot be read. The message is written to be shown to
    the user verbatim — no paths, no library internals. The one echo of
    archive text is a location name or platform slug in a library.json
    refusal, capped at `_ECHO_LIMIT` characters by `_echo`, so the user can
    find the entry to fix."""
