import logging
import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from app import household
from app.config import DATABASE_PATH, COVERS_DIR
from app.services import national, private_guard, series_defaults, series_names, series_number, word_search

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT NOT NULL,
    subtitle        TEXT,
    authors         TEXT,
    isbn            TEXT,
    isbn10          TEXT,
    media_type      TEXT NOT NULL DEFAULT 'book',
    cover_path      TEXT,
    publisher       TEXT,
    publish_year    INTEGER,
    page_count      INTEGER,
    description     TEXT,
    series_name     TEXT,
    series_position REAL,
    narrator        TEXT,
    duration_mins   INTEGER,
    location_id     INTEGER REFERENCES locations(id),
    abs_id          TEXT,
    source          TEXT NOT NULL DEFAULT 'manual',
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(isbn, media_type)
);

CREATE INDEX IF NOT EXISTS idx_items_isbn ON items(isbn);
CREATE INDEX IF NOT EXISTS idx_items_media_type ON items(media_type);
CREATE INDEX IF NOT EXISTS idx_items_title ON items(title COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_items_location ON items(location_id);
CREATE INDEX IF NOT EXISTS idx_items_abs_id ON items(abs_id);

CREATE TABLE IF NOT EXISTS locations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    sort_order INTEGER DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS scan_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    isbn       TEXT,
    media_type TEXT,
    result     TEXT NOT NULL,
    item_id    INTEGER REFERENCES items(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_items_authors ON items(authors COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_items_publish_year ON items(publish_year);
CREATE INDEX IF NOT EXISTS idx_items_series ON items(series_name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


# Versioned migrations: (version, description, sql)
# Append new migrations to the end. Never modify or reorder existing entries.
def _key_step(table: str) -> Callable[[sqlite3.Connection], None]:
    """A MIGRATIONS step that rebuilds `table` with its Households 1b key.

    `copy_edit` carries the table's `MIGRATION_TABLES` copy (old, new), so a
    legacy test fixture can reverse the copy edit (tests/conftest.py,
    `bootstrap_sql_before`). Resolved at call time: `KEY_SPECS` is defined
    below this point in the module.
    """
    def step(db: sqlite3.Connection) -> None:
        _rebuild_key(db, KEY_SPECS[table])

    step.table = table  # type: ignore[attr-defined]
    return step


#: The UPC key is a partial unique index, not part of the CREATE, so it is a
#: drop and create rather than a rebuild. Old and new definitions, as
#: MIGRATION_TABLES spells them.
UPC_INDEX_OLD = "CREATE UNIQUE INDEX IF NOT EXISTS idx_items_upc_type ON items(upc, media_type) WHERE upc IS NOT NULL;"
UPC_INDEX_NEW = "CREATE UNIQUE INDEX IF NOT EXISTS idx_items_upc_type ON items(household_id, upc, media_type) WHERE upc IS NOT NULL;"


def _upc_index_step(db: sqlite3.Connection) -> None:
    """Re-create `idx_items_upc_type` led by `household_id` (Households 1b).

    On the fresh path the index does not exist yet (MIGRATION_TABLES creates
    it after the migrations loop), so an absent index is created here, and
    the later `IF NOT EXISTS` line is a no-op. Returns without writing when
    the stored index already names `household_id`.
    """
    row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_items_upc_type'"
    ).fetchone()
    if row is not None and "household_id" in row[0]:
        return
    db.execute("DROP INDEX IF EXISTS idx_items_upc_type")
    db.execute(UPC_INDEX_NEW.rstrip(";"))


_upc_index_step.copy_edit = (UPC_INDEX_OLD, UPC_INDEX_NEW)  # type: ignore[attr-defined]


def _copy_reading_log_step(db: sqlite3.Connection) -> None:
    """Give every reading_log row to each member of its item's household
    (Households 2b, decision 8).

    Each `user_id IS NULL` row is copied once per member, any role, keeping
    its status, dates, notes and `created_at`; then the originals that were
    copied are deleted. A household with no member keeps its originals, so
    nothing is lost. Reads physical `items` across every household on
    purpose: trashed items keep their history.

    A step gets no benign-error shield, so it returns at once on a fresh
    install, where `reading_log`, `users` and `household_members` do not all
    exist yet (MIGRATION_TABLES creates them after this loop). Logs nothing
    (G3). It edits no MIGRATION_TABLES copy, so it has no `copy_edit`.
    """
    present = {
        r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name IN ('reading_log', 'users', 'household_members')"
        )
    }
    if len(present) < 3:
        return
    db.execute(
        "INSERT INTO reading_log "
        "(item_id, status, date_started, date_finished, notes, created_at, user_id) "
        "SELECT r.item_id, r.status, r.date_started, r.date_finished, r.notes, "
        "r.created_at, m.user_id FROM reading_log r "
        "JOIN items i ON i.id = r.item_id "
        "JOIN household_members m ON m.household_id = i.household_id "
        # An orphan membership (a user row long gone, G179) gets nothing:
        # copying it would fail the new foreign key and stop the boot.
        "JOIN users u ON u.id = m.user_id "
        "WHERE r.user_id IS NULL ORDER BY r.id, m.user_id"
    )
    db.execute(
        "DELETE FROM reading_log WHERE user_id IS NULL AND item_id IN ("
        "SELECT i.id FROM items i "
        "JOIN household_members m ON m.household_id = i.household_id "
        "JOIN users u ON u.id = m.user_id)"
    )


#: The retired `reading_log` table and its index, as `MIGRATION_TABLES`
#: spelled them before migration 119. Kept verbatim so a legacy test fixture
#: can put them back (`copy_edit` below; tests/conftest.py,
#: `bootstrap_sql_before`).
READING_LOG_CREATE = """CREATE TABLE IF NOT EXISTS reading_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    status        TEXT NOT NULL,
    date_started  TEXT,
    date_finished TEXT,
    notes         TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    user_id       INTEGER REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_reading_log_item ON reading_log(item_id);
"""

#: What `MIGRATION_TABLES` holds where `READING_LOG_CREATE` stood. Non-empty
#: and unique, because `bootstrap_sql_before` replaces it with the CREATE.
READING_LOG_RETIRED = "-- reading_log: retired by migration 119 (moved into user_reads)\n"

#: Tables a migration step has dropped, each with the version that dropped
#: it. `_is_benign_migration_error` forgives a `no such table` for one of
#: them from an entry older than that version, exactly as it forgives a
#: `MIGRATION_TABLES` name: on a fresh install entry 97's ALTER meets no
#: `reading_log`, and that is correct.
RETIRED_TABLES: dict[str, int] = {"reading_log": 119}


def _retire_reading_log_step(db: sqlite3.Connection) -> None:
    """Move `reading_log` into `user_reads`, then drop it (reading life 3a,
    design § 5).

    In order, in `_apply_callable`'s one transaction, so the copy and the
    drop commit together or not at all:

    1. **Copy.** Each log row with a user becomes a `finished` read with its
       dates and `created_at`. A row with no user is not carried.
    2. **Clear `date_finished`** on every `reading` / `paused` summary: an
       open read has no end (R3). The old toggle kept the date on
       read -> reading, so real databases hold such rows.
    3. **Backfill from the summary.** `reading` / `paused` get an open read
       from `date_started`; `dnf` a `dnf` read with no end; `read` with no
       copied read a `finished` read from its dates. Each is created now.
    4. **The summary wins.** For `read`, the latest copied read (the order
       key `reading.LATEST_ORDER` names, spelled out here because a
       migration must not depend on service code) takes the summary's dates.
    5. **Drop** `reading_log` and its index.

    The copy and the backfill join the physical `items` and `users`: a
    trashed item keeps its history, as in migration 99, and a row whose item
    or user is gone is not carried (G179). Returns at once when `reading_log` does not
    exist: a fresh install, or a second run. Without a `users` table (a
    database older than users) no row can name a user, so the step only
    drops. Logs nothing (G3).
    """
    present = {
        r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name IN ('reading_log', 'users')"
        )
    }
    if "reading_log" not in present:
        return
    if "users" in present:
        db.execute(
            "INSERT INTO user_reads "
            "(user_id, item_id, started_at, ended_at, outcome, created_at) "
            "SELECT r.user_id, r.item_id, r.date_started, r.date_finished, "
            "'finished', r.created_at FROM reading_log r "
            "JOIN items i ON i.id = r.item_id JOIN users u ON u.id = r.user_id "
            "ORDER BY r.id"
        )
        db.execute(
            "UPDATE user_item_state SET date_finished = NULL, "
            "updated_at = datetime('now') "
            "WHERE reading_status IN ('reading', 'paused') "
            "AND date_finished IS NOT NULL"
        )
        db.execute(
            "INSERT INTO user_reads "
            "(user_id, item_id, started_at, ended_at, outcome, created_at) "
            "SELECT s.user_id, s.item_id, s.date_started, "
            "CASE s.reading_status WHEN 'read' THEN s.date_finished END, "
            "CASE s.reading_status WHEN 'dnf' THEN 'dnf' "
            "WHEN 'read' THEN 'finished' END, datetime('now') "
            "FROM user_item_state s "
            "JOIN items i ON i.id = s.item_id JOIN users u ON u.id = s.user_id "
            "WHERE s.reading_status IN ('reading', 'paused', 'dnf') "
            "OR (s.reading_status = 'read' AND NOT EXISTS ("
            "SELECT 1 FROM user_reads c "
            "WHERE c.user_id = s.user_id AND c.item_id = s.item_id)) "
            "ORDER BY s.user_id, s.item_id"
        )
        db.execute(
            "UPDATE user_reads SET started_at = s.date_started, "
            "ended_at = s.date_finished "
            "FROM user_item_state s "
            "WHERE s.reading_status = 'read' "
            "AND s.user_id = user_reads.user_id AND s.item_id = user_reads.item_id "
            "AND user_reads.id = (SELECT l.id FROM user_reads l "
            "WHERE l.user_id = s.user_id AND l.item_id = s.item_id "
            "ORDER BY (l.outcome IS NULL) DESC, "
            "COALESCE(l.ended_at, l.created_at) DESC, l.id DESC LIMIT 1)"
        )
    db.execute("DROP INDEX IF EXISTS idx_reading_log_item")
    db.execute("DROP TABLE reading_log")


_retire_reading_log_step.copy_edit = (READING_LOG_CREATE, READING_LOG_RETIRED)  # type: ignore[attr-defined]


def _add_token_can_write(db: sqlite3.Connection) -> None:
    """Add `api_tokens.can_write` where it is missing (migration 154)."""
    cols = [r[1] for r in db.execute("PRAGMA table_info(api_tokens)")]
    if cols and "can_write" not in cols:
        db.execute("ALTER TABLE api_tokens ADD COLUMN can_write INTEGER NOT NULL DEFAULT 0")


def _add_kavita(db: sqlite3.Connection) -> None:
    """The Kavita records (#335), Kavita off where Komga is off, and `merged` on
    the Komga and RomM records.

    A flag with no row reads as on, so without the last step an upgrade would
    switch Kavita on for an install that chose Standard or Minimal (G135).
    """
    db.execute("""CREATE TABLE IF NOT EXISTS kavita_records (
    id             INTEGER PRIMARY KEY,
    chapter_id     INTEGER UNIQUE,
    item_id        INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    library_id     INTEGER NOT NULL,
    series_id      INTEGER NOT NULL,
    file_path      TEXT,
    file_hash      TEXT,
    sent           TEXT,
    adopted        INTEGER NOT NULL DEFAULT 0,
    link_pending   INTEGER NOT NULL DEFAULT 0,
    missing_since  TEXT,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at     TEXT NOT NULL DEFAULT (datetime('now'))
)""")
    for name, column in (("item", "item_id"), ("path", "file_path"), ("hash", "file_hash")):
        db.execute(f"CREATE INDEX IF NOT EXISTS idx_kavita_records_{name} ON kavita_records({column})")
    db.execute(
        "INSERT OR IGNORE INTO settings (key, value) SELECT 'feature.kavita', '0' "
        "WHERE EXISTS (SELECT 1 FROM settings WHERE key = 'feature.komga' AND value = '0')")
    for table in ("komga_records", "romm_records"):
        columns = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
        # No table yet: MIGRATION_TABLES makes it with the column.
        if columns and "merged" not in columns:
            db.execute(f"ALTER TABLE {table} ADD COLUMN merged INTEGER NOT NULL DEFAULT 0")


MIGRATIONS: Sequence[tuple[int, str, str | Callable[[sqlite3.Connection], None]]] = (
    (1,  "Add reading_status column",         "ALTER TABLE items ADD COLUMN reading_status TEXT DEFAULT NULL"),
    (2,  "Add date_started column",           "ALTER TABLE items ADD COLUMN date_started TEXT DEFAULT NULL"),
    (3,  "Add date_finished column",          "ALTER TABLE items ADD COLUMN date_finished TEXT DEFAULT NULL"),
    (4,  "Add estimated_value column",        "ALTER TABLE items ADD COLUMN estimated_value REAL DEFAULT NULL"),
    (5,  "Add value_updated_at column",       "ALTER TABLE items ADD COLUMN value_updated_at TEXT DEFAULT NULL"),
    (6,  "Add upc column",                    "ALTER TABLE items ADD COLUMN upc TEXT DEFAULT NULL"),
    (7,  "Add hardcover_book_id column",      "ALTER TABLE items ADD COLUMN hardcover_book_id INTEGER DEFAULT NULL"),
    (8,  "Add hardcover_edition_id column",   "ALTER TABLE items ADD COLUMN hardcover_edition_id INTEGER DEFAULT NULL"),
    (9,  "Add hardcover_user_book_id column", "ALTER TABLE items ADD COLUMN hardcover_user_book_id INTEGER DEFAULT NULL"),
    (10, "Add owned column",                  "ALTER TABLE items ADD COLUMN owned INTEGER NOT NULL DEFAULT 1"),
    (11, "Add platform column",               "ALTER TABLE items ADD COLUMN platform TEXT DEFAULT NULL"),
    (12, "Add scan_log mode column",          "ALTER TABLE scan_log ADD COLUMN mode TEXT DEFAULT 'add'"),
    (13, "Add users token_version column",    "ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 1"),
    (14, "Add abs_library_id column",         "ALTER TABLE items ADD COLUMN abs_library_id TEXT DEFAULT NULL"),
    (15, "Add manual_value column",           "ALTER TABLE items ADD COLUMN manual_value REAL DEFAULT NULL"),
    (16, "Add series_meta complete column",   "ALTER TABLE series_meta ADD COLUMN complete INTEGER DEFAULT NULL"),
    (17, "Add series_meta hc_total column",   "ALTER TABLE series_meta ADD COLUMN hc_total INTEGER DEFAULT NULL"),
    (18, "Add series_meta hc_missing column", "ALTER TABLE series_meta ADD COLUMN hc_missing INTEGER DEFAULT NULL"),
    (19, "Add series_meta hc_checked_at column", "ALTER TABLE series_meta ADD COLUMN hc_checked_at TEXT DEFAULT NULL"),
    # 20-21 re-file barcodes landed in the wrong column before #20 was fixed.
    # Both are plain UPDATEs rather than schema changes, and both are written
    # to be idempotent + collision-safe: _backfill_versions() replays every
    # migration on a pre-version-tracking database and only swallows
    # OperationalError, so an IntegrityError here would abort startup.
    (20, "Canonicalize UPC codes to EAN-13",
     """UPDATE items SET upc = '0' || upc
        WHERE upc IS NOT NULL AND length(upc) = 12
          AND NOT EXISTS (SELECT 1 FROM items o
                          WHERE o.upc = '0' || items.upc
                            AND o.media_type = items.media_type)"""),
    (21, "Re-file UPC barcodes stored in the isbn column",
     """UPDATE items SET upc = isbn, isbn = NULL, isbn10 = NULL
        WHERE upc IS NULL AND isbn IS NOT NULL AND length(isbn) = 13
          AND isbn NOT LIKE '978%' AND isbn NOT LIKE '979%'
          AND NOT EXISTS (SELECT 1 FROM items o
                          WHERE o.upc = items.isbn
                            AND o.media_type = items.media_type)"""),
    (22, "Add language column", "ALTER TABLE items ADD COLUMN language TEXT DEFAULT NULL"),
    (23, "Backfill language from ISBN registration group",
     """UPDATE items SET language = CASE
            WHEN substr(isbn, 1, 5) = '97910' THEN 'fr'
            WHEN substr(isbn, 1, 5) = '97884' THEN 'es'
            WHEN substr(isbn, 1, 5) = '97885' THEN 'pt'
            WHEN substr(isbn, 1, 5) = '97887' THEN 'da'
            WHEN substr(isbn, 1, 5) = '97888' THEN 'it'
            WHEN substr(isbn, 1, 5) = '97912' THEN 'it'
            WHEN substr(isbn, 1, 5) = '97890' THEN 'nl'
            WHEN substr(isbn, 1, 5) = '97891' THEN 'sv'
            WHEN substr(isbn, 1, 5) = '97911' THEN 'ko'
            WHEN substr(isbn, 1, 4) = '9780' THEN 'en'
            WHEN substr(isbn, 1, 4) = '9781' THEN 'en'
            WHEN substr(isbn, 1, 4) = '9798' THEN 'en'
            WHEN substr(isbn, 1, 4) = '9782' THEN 'fr'
            WHEN substr(isbn, 1, 4) = '9783' THEN 'de'
            WHEN substr(isbn, 1, 4) = '9784' THEN 'ja'
            WHEN substr(isbn, 1, 4) = '9785' THEN 'ru'
            WHEN substr(isbn, 1, 4) = '9787' THEN 'zh'
            ELSE NULL
        END
        WHERE language IS NULL AND isbn IS NOT NULL"""),
    (24, "Add confirmed legacy book barcode mappings",
     """CREATE TABLE IF NOT EXISTS legacy_book_mappings (
            barcode      TEXT PRIMARY KEY,
            isbn13       TEXT NOT NULL,
            confirmed_at TEXT NOT NULL DEFAULT (datetime('now')),
            CHECK(length(barcode) = 17 AND barcode NOT GLOB '*[^0-9]*'),
            CHECK(length(isbn13) = 13
                  AND isbn13 NOT GLOB '*[^0-9]*'
                  AND substr(isbn13, 1, 3) IN ('978', '979'))
        )"""),
    (25, "Add first-class physical copies",
     """CREATE TABLE IF NOT EXISTS item_copies (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id            INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
            copy_number        INTEGER NOT NULL,
            location_id        INTEGER REFERENCES locations(id) ON DELETE SET NULL,
            condition          TEXT,
            notes              TEXT,
            acquired_date      TEXT,
            acquisition_source TEXT,
            acquisition_price  REAL CHECK(acquisition_price IS NULL OR acquisition_price >= 0),
            provenance         TEXT,
            copy_barcode       TEXT UNIQUE,
            is_primary         INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0, 1)),
            created_at         TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at         TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(item_id, copy_number)
        )"""),
    (26, "Backfill primary copies from legacy locations",
     """INSERT INTO item_copies (item_id, copy_number, location_id, is_primary)
        SELECT i.id, 1, i.location_id, 1 FROM items i
        WHERE i.owned = 1 AND i.location_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM item_copies c WHERE c.item_id = i.id)"""),
    (27, "Add parent relationship to locations",
     "ALTER TABLE locations ADD COLUMN parent_id INTEGER REFERENCES locations(id) ON DELETE RESTRICT"),
    (28, "Add node label to locations",
     "ALTER TABLE locations ADD COLUMN label TEXT DEFAULT NULL"),
    (29, "Backfill flat locations as hierarchy roots",
     "UPDATE locations SET label = name WHERE label IS NULL"),
    (30, "Index hierarchical location children",
     "CREATE INDEX IF NOT EXISTS idx_locations_parent ON locations(parent_id, sort_order)"),
    (31, "Add physical copy shelf position",
     "ALTER TABLE item_copies ADD COLUMN position_order INTEGER DEFAULT NULL"),
    (32, "Add durable cover-review dismissal",
     "ALTER TABLE items ADD COLUMN cover_review_dismissed INTEGER NOT NULL DEFAULT 0"),
    # 33 and 34 are numbered entries *as well as* MIGRATION_TABLES copies, so
    # that 35 and 36 find their tables on the upgrade path. The loop above runs
    # before executescript(MIGRATION_TABLES), and _is_benign_migration_error
    # answers "benign" for `no such table` whenever the table is named in
    # MIGRATION_TABLES — so a CREATE that lived only there would let the seeds
    # be recorded as applied without ever running. The next person will reach
    # for MIGRATION_TABLES alone; this is why that is not enough.
    (33, "Add named lists",
     """CREATE TABLE IF NOT EXISTS lists (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    slug       TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
)"""),
    (34, "Add list membership",
     """CREATE TABLE IF NOT EXISTS list_items (
    list_id  INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
    item_id  INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    added_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (list_id, item_id)
)"""),
    (35, "Seed the wishlist",
     "INSERT OR IGNORE INTO lists (slug, name) VALUES ('wishlist', 'Wishlist')"),
    (36, "Put every unowned item on the wishlist",
     """INSERT OR IGNORE INTO list_items (list_id, item_id)
        SELECT (SELECT id FROM lists WHERE slug = 'wishlist'), id
        FROM items WHERE owned = 0"""),
    # 37 and 38 are the soft-delete seam. Nothing sets either column yet:
    # deletes still hard-delete, and the Trash plan is what starts writing a
    # timestamp here. The column exists now so the read side (the items_live
    # view and its lint) can land on its own, against an unchanged suite.
    #
    # Both go in MIGRATIONS *only* — deliberately not in SCHEMA's CREATE TABLE
    # items. A fresh install runs SCHEMA and then, because schema_version is
    # empty, _backfill_versions executes every migration's SQL; a SCHEMA copy
    # of the column would make 37 raise "duplicate column name", which
    # _is_benign_migration_error forgives only for versions <= 21, so startup
    # would abort. test_cover_review_dismissed_defaults_to_zero_on_a_fresh_bootstrap
    # pins exactly this for migration 32, and none of the columns added to
    # items since v1 appears in SCHEMA's CREATE. item_copies is the same story
    # by the precedent of 31's position_order, which is likewise absent from
    # the MIGRATION_TABLES copy of the table.
    (37, "Add soft-delete timestamp to items",
     "ALTER TABLE items ADD COLUMN deleted_at TEXT DEFAULT NULL"),
    (38, "Add soft-delete timestamp to item copies",
     "ALTER TABLE item_copies ADD COLUMN deleted_at TEXT DEFAULT NULL"),
    # 39 goes in MIGRATION_TABLES *as well*, which is the opposite of what 37
    # and 38 just above deliberately do — and the difference is only where the
    # table is created, not a change of policy.
    #
    # `items` and `item_copies` exist before the loop runs (SCHEMA creates the
    # first, and the second is reached the same way on any database old enough
    # to have one), so on a fresh install their ALTERs actually *execute*, and
    # a copy of the column in the CREATE would make them raise "duplicate
    # column name" — which _is_benign_migration_error forgives only for
    # versions <= 21, so startup would abort.
    #
    # `tags` is created by executescript(MIGRATION_TABLES), which runs *after*
    # this loop. So on a fresh database this ALTER answers "no such table:
    # tags" and is skipped — benign, because _is_benign_migration_error checks
    # that MIGRATION_TABLES names the table. The fresh path therefore never
    # applies the column, and the CREATE below is the only thing that can give
    # it to a new install. Both places, or one of the two bootstrap routes ends
    # up without the column (G1).
    (39, "Add tags media_type scope column",
     "ALTER TABLE tags ADD COLUMN media_type TEXT DEFAULT NULL"),
    # 40 is a new table, so it follows 33/34 rather than 37/38: the CREATE is a
    # numbered entry *and* lives in MIGRATION_TABLES. The numbered copy runs
    # first on an upgrade; the MIGRATION_TABLES copy runs on every boot and is
    # the only one a fresh install ever executes. A CREATE that lived in one
    # place only would leave one of the two bootstrap routes without the table
    # (G1; test_schema_parity pins the pair). The index is in MIGRATION_TABLES
    # alone, since a numbered entry is a single statement.
    (40, "Add price history",
     "CREATE TABLE IF NOT EXISTS price_history ("
     " id INTEGER PRIMARY KEY AUTOINCREMENT,"
     " item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,"
     " price REAL,"
     " source TEXT NOT NULL DEFAULT 'isbndb',"
     " observed_at TEXT NOT NULL DEFAULT (datetime('now')))"),
    # A feature with no flag row reads as on, and price_alerts is new in the
    # same release, so an upgrade would switch it on for every install — even
    # one that applied Standard or Minimal. Start it the way Valuation stands:
    # off where Valuation is off (it spends the same ISBNdb key), untouched
    # elsewhere. INSERT OR IGNORE keeps a choice already made. A fresh
    # database has no feature rows, so this is a no-op there.
    (41, "Start price alerts off where Valuation is off",
     """INSERT OR IGNORE INTO settings (key, value)
        SELECT 'feature.price_alerts', '0'
        WHERE EXISTS (SELECT 1 FROM settings
                      WHERE key = 'feature.valuation' AND value = '0')"""),
    (42, "Add cover edition ISBN", "ALTER TABLE items ADD COLUMN cover_edition_isbn TEXT"),
    (43, "Add cover edition language", "ALTER TABLE items ADD COLUMN cover_edition_language TEXT"),
    # A feature with no flag row reads as on, and collector is new in the same
    # release, so an upgrade would switch it on for every install — even one
    # that applied Standard or Minimal. Start it off where Valuation is off,
    # untouched elsewhere (same shape as 41). INSERT OR IGNORE keeps a choice
    # already made. A fresh database has no feature rows, so this is a no-op.
    (44, "Start collector tools off where Valuation is off",
     """INSERT OR IGNORE INTO settings (key, value)
        SELECT 'feature.collector', '0'
        WHERE EXISTS (SELECT 1 FROM settings
                      WHERE key = 'feature.valuation' AND value = '0')"""),
    # 45 and 46 are new tables, so like 40 each is a numbered entry *and* a
    # MIGRATION_TABLES copy (G1). A NULL foreign key never carries domain
    # meaning here: ON DELETE SET NULL would turn an audit of a deleted
    # location into a whole-library one, and a purged copy's entry into an
    # item-level one. So scope and location_name (45) and copy_specific (46)
    # are stored explicitly. The 46 index lives in MIGRATION_TABLES alone.
    (45, "Add audit sessions",
     "CREATE TABLE IF NOT EXISTS audit_sessions ("
     " id INTEGER PRIMARY KEY AUTOINCREMENT,"
     " location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,"
     " started_at TEXT NOT NULL DEFAULT (datetime('now')),"
     " finished_at TEXT,"
     " notes TEXT,"
     " scope TEXT NOT NULL CHECK (scope IN ('location', 'library')),"
     " location_name TEXT NOT NULL)"),
    (46, "Add audit entries",
     "CREATE TABLE IF NOT EXISTS audit_entries ("
     " id INTEGER PRIMARY KEY AUTOINCREMENT,"
     " session_id INTEGER NOT NULL REFERENCES audit_sessions(id) ON DELETE CASCADE,"
     " item_id INTEGER REFERENCES items(id) ON DELETE SET NULL,"
     " copy_id INTEGER REFERENCES item_copies(id) ON DELETE SET NULL,"
     " location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,"
     " raw_code TEXT NOT NULL,"
     " result TEXT NOT NULL,"
     " copy_specific INTEGER NOT NULL DEFAULT 0 CHECK (copy_specific IN (0, 1)),"
     " scanned_at TEXT NOT NULL DEFAULT (datetime('now')))"),
    # MIGRATIONS-only, never in the item_copies CREATE — the deliberate
    # exception to G1's headline rule, for the reason given at 37/38 above
    # (and 31's position_order): a CREATE copy makes this ALTER raise
    # "duplicate column name" on a fresh install, which
    # _is_benign_migration_error forgives only for versions <= 21, so startup
    # would abort. test_schema_parity accepts a MIGRATIONS-only column.
    (47, "Add missing-since mark to item copies",
     "ALTER TABLE item_copies ADD COLUMN missing_since TEXT DEFAULT NULL"),
    # A new table, so a numbered entry *and* a MIGRATION_TABLES copy (G1).
    # One plain single-statement string, like 45/46 (G16).
    (48, "Add duplicate dismissals",
     "CREATE TABLE IF NOT EXISTS duplicate_dismissals ("
     " item_a_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,"
     " item_b_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,"
     " created_at TEXT NOT NULL DEFAULT (datetime('now')),"
     " PRIMARY KEY (item_a_id, item_b_id),"
     " CHECK (item_a_id < item_b_id))"),
    # Two new tables, so a numbered entry *and* a MIGRATION_TABLES copy each
    # (G1). One plain single-statement string per entry, like 45/46 (G16).
    # No logging here (G3).
    (49, "Add release watches",
     "CREATE TABLE IF NOT EXISTS release_watches ("
     " id INTEGER PRIMARY KEY AUTOINCREMENT,"
     " series_name TEXT NOT NULL UNIQUE COLLATE NOCASE,"
     " checked_at TEXT,"
     " check_state TEXT,"
     " created_at TEXT NOT NULL DEFAULT (datetime('now')))"),
    (50, "Add upcoming releases",
     "CREATE TABLE IF NOT EXISTS upcoming_releases ("
     " id INTEGER PRIMARY KEY AUTOINCREMENT,"
     " watch_id INTEGER NOT NULL REFERENCES release_watches(id) ON DELETE CASCADE,"
     " hc_book_id INTEGER NOT NULL,"
     " title TEXT NOT NULL,"
     " authors TEXT,"
     " cover_url TEXT,"
     " series_position REAL,"
     " release_date TEXT,"
     " notified_at TEXT,"
     " reminded_at TEXT,"
     " dismissed INTEGER NOT NULL DEFAULT 0,"
     " created_at TEXT NOT NULL DEFAULT (datetime('now')),"
     " UNIQUE (watch_id, hc_book_id))"),
    # A feature with no flag row reads as on, and release_radar is new in the
    # same release, so an upgrade would switch it on for every install — even
    # one that turned Hardcover off, where the daily pass would spend the
    # token. Start it off where Hardcover is off (its profile matches
    # Hardcover's), untouched elsewhere. INSERT OR IGNORE keeps a choice
    # already made. A fresh database has no feature rows, so this is a no-op
    # there.
    (51, "Start release radar off where Hardcover is off",
     """INSERT OR IGNORE INTO settings (key, value)
        SELECT 'feature.release_radar', '0'
        WHERE EXISTS (SELECT 1 FROM settings
                      WHERE key = 'feature.hardcover' AND value = '0')"""),
    (52, "Add API tokens",
     "CREATE TABLE IF NOT EXISTS api_tokens ("
     " id INTEGER PRIMARY KEY AUTOINCREMENT,"
     " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
     " name TEXT NOT NULL,"
     " token_hash TEXT NOT NULL UNIQUE,"
     " prefix TEXT NOT NULL,"
     " last_used_at TEXT,"
     " created_at TEXT NOT NULL DEFAULT (datetime('now')))"),
    # A feature with no flag row reads as on, so an upgrade would switch the
    # new, Everything-only `api` feature on for every install (G135). Start it
    # off wherever an install exists, keyed on `users` having a row. INSERT OR
    # IGNORE keeps a choice already made. On a fresh install `users` does not
    # exist yet during `_backfill_versions` (MIGRATION_TABLES creates it
    # afterwards), so the statement raises `no such table: users`; that is
    # benign via `_is_benign_migration_error` because `users` is a
    # MIGRATION_TABLES table, and the setup wizard's apply_profile writes the
    # row.
    (53, "Start API tokens off on upgrade",
     """INSERT OR IGNORE INTO settings (key, value)
        SELECT 'feature.api', '0'
        WHERE EXISTS (SELECT 1 FROM users)"""),
    # The UI language this user picked; NULL follows the browser (app/i18n.py).
    (54, "Add users language", "ALTER TABLE users ADD COLUMN language TEXT"),
    # A feature with no flag row reads as on, and buy_links is new in the same
    # release, so an upgrade would switch it on for every install — even one
    # that applied Standard or Minimal (G135). Start it off where Valuation is
    # off, untouched elsewhere (same shape as 41). INSERT OR IGNORE keeps a
    # choice already made. A fresh database has no feature rows, so this is a
    # no-op there.
    (55, "Start buy links off where Valuation is off",
     """INSERT OR IGNORE INTO settings (key, value)
        SELECT 'feature.buy_links', '0'
        WHERE EXISTS (SELECT 1 FROM settings
                      WHERE key = 'feature.valuation' AND value = '0')"""),
    # Migration-only, like the 37/38 note: the column is NOT in SCHEMA. Not
    # unique on purpose (G71): Audiobookshelf can hold one ASIN in two
    # libraries. An edition identifier like isbn/upc.
    (56, "Add items ASIN", "ALTER TABLE items ADD COLUMN asin TEXT"),
    (57, "Index items ASIN", "CREATE INDEX IF NOT EXISTS idx_items_asin ON items(asin)"),
    # Board games (#167). Migration-only, like 56: the columns are NOT in
    # SCHEMA. Play time reuses `duration_mins`. `bgg_id` is not unique: two
    # copies of one game in two editions share it, as two pressings share a
    # MusicBrainz release group.
    (58, "Add items BoardGameGeek id", "ALTER TABLE items ADD COLUMN bgg_id INTEGER"),
    (59, "Add items minimum players", "ALTER TABLE items ADD COLUMN min_players INTEGER"),
    (60, "Add items maximum players", "ALTER TABLE items ADD COLUMN max_players INTEGER"),
    (61, "Add items minimum age", "ALTER TABLE items ADD COLUMN min_age INTEGER"),
    (62, "Index items BoardGameGeek id", "CREATE INDEX IF NOT EXISTS idx_items_bgg_id ON items(bgg_id)"),
    # The name an item is known by in its original language, when it is filed
    # under another: BGG's English name for a game filed under its German box
    # title. Browse search matches it. Migration-only, like 56.
    (63, "Add items original title", "ALTER TABLE items ADD COLUMN original_title TEXT"),
    # The series number as typed (`3.10`, `44a`), only when it differs from
    # `series_position`'s own rendering (#206). Migration-only, like 56.
    (64, "Add items series label", "ALTER TABLE items ADD COLUMN series_label TEXT"),
    # Households 1a (the tenancy seam). Every tenant row belongs to one
    # household; an upgrade puts every existing row and user in household 1.
    #
    # 65 and 66 are numbered entries *as well as* MIGRATION_TABLES copies, for
    # the reason given above 33: the seeds in 67 and 68 run in this loop,
    # before executescript(MIGRATION_TABLES), and a CREATE that lived only
    # there would let them be recorded as applied without running. Every
    # upgraded user would then have no membership.
    (65, "Add households",
     """CREATE TABLE IF NOT EXISTS households (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
)"""),
    (66, "Add household members",
     """CREATE TABLE IF NOT EXISTS household_members (
    household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role         TEXT NOT NULL CHECK (role IN ('owner', 'member', 'viewer')),
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (household_id, user_id)
)"""),
    (67, "Seed the first household",
     "INSERT OR IGNORE INTO households (id, name) VALUES (1, 'Library')"),
    # On a fresh install `users` does not exist yet during `_backfill_versions`,
    # so this raises `no such table: users`, which is benign (`users` is a
    # MIGRATION_TABLES table). That is correct: a fresh install has no users,
    # and /setup adds the first membership.
    (68, "Put every user in the first household",
     """INSERT OR IGNORE INTO household_members (household_id, user_id, role)
        SELECT 1, id, CASE role WHEN 'admin' THEN 'owner'
                                WHEN 'editor' THEN 'member'
                                ELSE 'viewer' END
        FROM users"""),
    # 69-78: one column per direct tenant table, NOT NULL DEFAULT 1 so every
    # existing row lands in household 1. No REFERENCES: SQLite cannot add a
    # foreign key with a non-NULL default by ALTER. The column is in SCHEMA
    # for none of them (the fresh path replays these ALTERs, and a copy would
    # raise `duplicate column name` above v21). It is in the MIGRATION_TABLES
    # CREATE of tags, borrowers, series_meta, share_links and
    # valuation_history only — the tables a fresh install creates there, where
    # the ALTER is forgiven as `no such table` (G1). release_watches and
    # audit_sessions are created by numbered entries 49 and 45 on both paths,
    # so their ALTER always runs and their MIGRATION_TABLES copy stays as is,
    # like item_copies.position_order.
    (69, "Add items household",
     "ALTER TABLE items ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    (70, "Add locations household",
     "ALTER TABLE locations ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    (71, "Add scan_log household",
     "ALTER TABLE scan_log ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    (72, "Add tags household",
     "ALTER TABLE tags ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    (73, "Add borrowers household",
     "ALTER TABLE borrowers ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    (74, "Add series_meta household",
     "ALTER TABLE series_meta ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    (75, "Add share_links household",
     "ALTER TABLE share_links ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    (76, "Add valuation_history household",
     "ALTER TABLE valuation_history ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    (77, "Add release_watches household",
     "ALTER TABLE release_watches ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    (78, "Add audit_sessions household",
     "ALTER TABLE audit_sessions ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    # Households 1b: the identifier keys become unique per household. Each is
    # a Python step run by `_apply_callable` (one transaction, foreign keys
    # off, legacy_alter_table on); `_rebuild_key` keeps every other byte of
    # the table. KEY_SPECS holds the clauses.
    (79, "Make the ISBN key unique per household", _key_step("items")),
    (80, "Make the UPC key unique per household", _upc_index_step),
    (81, "Make location names unique per household", _key_step("locations")),
    (82, "Make tag names unique per household", _key_step("tags")),
    (83, "Make borrower names unique per household", _key_step("borrowers")),
    (84, "Make series names unique per household", _key_step("series_meta")),
    (85, "Make release-watch names unique per household", _key_step("release_watches")),
    # periodical_publications becomes a direct tenant table: a column (G1: the
    # MIGRATION_TABLES copy carries it too; on a fresh install this ALTER is
    # `no such table`, benign for a MIGRATION_TABLES table), a backfill, then
    # its per-household key.
    (86, "Add periodical_publications household",
     "ALTER TABLE periodical_publications ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1"),
    # Each publication takes the lowest household among its issues' items, or
    # household 1 when it has none. One shared by two households is not split:
    # that state needs a second household, which nothing could create.
    (87, "Give each periodical publication its household",
     """UPDATE periodical_publications SET household_id = COALESCE(
            (SELECT MIN(i.household_id) FROM periodical_issues pi
             JOIN items i ON i.id = pi.item_id
             WHERE pi.publication_id = periodical_publications.id), 1)"""),
    (88, "Make periodical ISSNs unique per household", _key_step("periodical_publications")),
    # Households 1b (design decision 9): the column only. Nothing reads or
    # writes it yet; every existing and every new row is 'household'.
    # Migration-only like `asin`, so a fresh install gets it here too. It
    # stays out of archive._ITEM_COLUMNS (G89): an omitted column takes its
    # default, and only a whitelisted one can arrive as an explicit None.
    (89, "Add items visibility",
     "ALTER TABLE items ADD COLUMN visibility TEXT NOT NULL DEFAULT 'household' "
     "CHECK (visibility IN ('public', 'household', 'private'))"),
    # Households 2a (item 14a). One statement per entry: bootstrap_sql_before
    # strips only the first ALTER it finds in an entry. The server-admin flag
    # carries the old global admin role's instance duties; library roles now
    # come from household_members.
    (90, "Add users server-admin flag",
     "ALTER TABLE users ADD COLUMN is_server_admin INTEGER NOT NULL DEFAULT 0"),
    (91, "Make every admin a server admin",
     "UPDATE users SET is_server_admin = 1 WHERE role = 'admin'"),
    # A token reads the library it was made in (Dan, 2026-11-30). Existing
    # tokens keep the library they read today: their user's lowest membership.
    (92, "Add api_tokens household",
     "ALTER TABLE api_tokens ADD COLUMN household_id INTEGER "
     "REFERENCES households(id) ON DELETE CASCADE"),
    (93, "Give each API token its library",
     "UPDATE api_tokens SET household_id = (SELECT MIN(m.household_id) "
     "FROM household_members m WHERE m.user_id = api_tokens.user_id) "
     "WHERE household_id IS NULL"),
    (94, "Add household invites",
     """CREATE TABLE IF NOT EXISTS household_invites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('owner','member','viewer')),
    label TEXT,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL,
    used_at TEXT,
    used_by INTEGER REFERENCES users(id) ON DELETE SET NULL
)"""),
    # Households 2b (item 14b). 95 and 96 are numbered entries *as well as*
    # MIGRATION_TABLES copies, as 65, 66 and 94 are: the copies in 99 and 100
    # run in this loop, before executescript(MIGRATION_TABLES), and a CREATE
    # that lived only there would let them be recorded as applied without
    # running. One statement per entry (bootstrap_sql_before strips only the
    # first ALTER in an entry). Each new column is also the last line of its
    # table's MIGRATION_TABLES CREATE (G1). lent_by NULL means "lender
    # unknown" and nothing else (G146).
    (95, "Add per-user item state",
     """CREATE TABLE IF NOT EXISTS user_item_state (
    user_id                INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id                INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    reading_status         TEXT,
    date_started           TEXT,
    date_finished          TEXT,
    hardcover_user_book_id INTEGER,
    updated_at             TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, item_id)
)"""),
    (96, "Add per-user settings",
     """CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key     TEXT NOT NULL,
    value   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, key)
)"""),
    (97, "Add reading_log user",
     "ALTER TABLE reading_log ADD COLUMN user_id INTEGER "
     "REFERENCES users(id) ON DELETE CASCADE"),
    (98, "Add checkouts lender",
     "ALTER TABLE checkouts ADD COLUMN lent_by INTEGER "
     "REFERENCES users(id) ON DELETE SET NULL"),
    # Decision 8: every member of an item's household, any role, gets the
    # item's status and dates; trashed and *neither* items included. A ''
    # status copies as NULL, and no all-NULL row is created. The Hardcover
    # account id goes only to the lowest-id server admin (the account the
    # instance token stands in for), and only in a household that user
    # belongs to. Reads physical items across every household on purpose.
    # On a fresh install `users` does not exist yet during
    # `_backfill_versions`, so this raises `no such table: users`, which is
    # benign (`users` is a MIGRATION_TABLES table) and correct: a fresh
    # install has no reading state to copy. Same shape as 68.
    (99, "Copy reading state to every library member",
     """INSERT OR IGNORE INTO user_item_state
            (user_id, item_id, reading_status, date_started, date_finished,
             hardcover_user_book_id)
        SELECT m.user_id, i.id, NULLIF(i.reading_status, ''), i.date_started,
               i.date_finished,
               CASE WHEN m.user_id = (SELECT MIN(id) FROM users
                                      WHERE is_server_admin = 1)
                    THEN i.hardcover_user_book_id END
        FROM items i JOIN household_members m ON m.household_id = i.household_id
        JOIN users u ON u.id = m.user_id
        WHERE NULLIF(i.reading_status, '') IS NOT NULL
           OR i.date_started IS NOT NULL
           OR i.date_finished IS NOT NULL
           OR (i.hardcover_user_book_id IS NOT NULL
               AND m.user_id = (SELECT MIN(id) FROM users
                                WHERE is_server_admin = 1))"""),
    (100, "Copy the reading log to every library member", _copy_reading_log_step),
    # External sign-in identities. Its MIGRATION_TABLES copy is identical; on
    # a fresh install this creates the table during `_backfill_versions`
    # (a REFERENCES to a not-yet-created `users` is legal in SQLite).
    (101, "Add user identities",
     """CREATE TABLE IF NOT EXISTS user_identities (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    issuer       TEXT NOT NULL,
    subject      TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    last_used_at TEXT,
    UNIQUE (issuer, subject),
    UNIQUE (user_id, issuer)
)"""),
    # Reading life: a personal rating, 1-10 half-stars (7 = 3½ stars), NULL
    # unrated. Two entries, one statement each (bootstrap_sql_before strips
    # only the first ALTER in an entry). user_item_state's column comes
    # first so the schema never holds a personal `items` column without its
    # `user_item_state` twin, which `items_live` reads in its place. The
    # `items` column is the frozen twin: the view needs it to place the
    # column, and nothing writes it (`item_write._pop_personal`).
    # Migration-only like `visibility` (89), so a fresh install gets it here.
    (102, "Add user_item_state rating",
     "ALTER TABLE user_item_state ADD COLUMN rating INTEGER"),
    (103, "Add items rating",
     "ALTER TABLE items ADD COLUMN rating INTEGER"),
    # Borrow requests between libraries (Households 3, slice 2). 104-107 are
    # numbered entries *as well as* MIGRATION_TABLES copies, identical, as 95,
    # 96 and 101 are. On a fresh install 104 runs in this loop before `users`,
    # `items` and `checkouts` exist; SQLite allows the forward references.
    # One statement per entry: the runner executes each entry once.
    # The table is a direct tenant table: `household_id` is the item's
    # library, stamped at insert. `status` carries the state, and no NULL
    # does (G146): `decided_by` NULL on a decided row means the decider's
    # account was deleted, and `checkout_id` NULL on an approved row means
    # the loan row was deleted. Nothing else.
    (104, "Add borrow requests",
     """CREATE TABLE IF NOT EXISTS borrow_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id  INTEGER NOT NULL,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    requester_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','approved','declined','cancelled')),
    note          TEXT,
    reply         TEXT,
    decided_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at    TEXT,
    checkout_id   INTEGER REFERENCES checkouts(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
)"""),
    # One pending request per (item, requester); a decided row frees the slot.
    (105, "Add borrow requests pending key",
     "CREATE UNIQUE INDEX IF NOT EXISTS idx_borrow_requests_pending "
     "ON borrow_requests(item_id, requester_id) WHERE status = 'pending'"),
    (106, "Add borrow requests household index",
     "CREATE INDEX IF NOT EXISTS idx_borrow_requests_household "
     "ON borrow_requests(household_id, status)"),
    (107, "Add borrow requests requester index",
     "CREATE INDEX IF NOT EXISTS idx_borrow_requests_requester "
     "ON borrow_requests(requester_id)"),
    # The account a borrower stands for, if any. NULL means no account is
    # linked, and nothing else (G146): deleting the account unlinks the
    # borrower and keeps the borrower and its loans. Added by ALTER, not a
    # rebuild (G178). In MIGRATION_TABLES and _COPY_BORROWERS_NEW it sits
    # after created_at and before the UNIQUE table constraint; in
    # _COPY_BORROWERS_OLD it is the last column. No inline SQL comment on
    # the line in any copy: bootstrap_sql_before's strip regexes stop at the
    # first comma.
    (108, "Add borrowers user",
     "ALTER TABLE borrowers ADD COLUMN user_id INTEGER "
     "REFERENCES users(id) ON DELETE SET NULL"),
    # Share-link expiry and creator. Both columns are nullable. A NULL
    # expires_at means the link never expires. A NULL created_by means only
    # that the creator is unknown or deleted, and nothing else (G146).
    # Deleting the creator nulls created_by and leaves the link serving. In
    # the MIGRATION_TABLES CREATE both lines sit after created_at and carry
    # no inline SQL comment: bootstrap_sql_before's strip regexes stop at
    # the first comma (G193).
    (109, "Add share_links expiry",
     "ALTER TABLE share_links ADD COLUMN expires_at TEXT"),
    (110, "Add share_links creator",
     "ALTER TABLE share_links ADD COLUMN created_by INTEGER "
     "REFERENCES users(id) ON DELETE SET NULL"),
    # Hardcover's book list for a series, cached by the completeness check.
    # The column is JSON: Hardcover's raw list exactly as get_series_books
    # returns it, with no status labels. NULL means "no list stored" (never
    # checked, checked before 111, or imported from an archive), and nothing
    # else. It is deliberately not archived, because it is a cache. In
    # MIGRATION_TABLES and _COPY_SERIES_META_NEW it sits after hc_checked_at
    # and before the PRIMARY KEY constraint; in _COPY_SERIES_META_OLD it is
    # the last column. No copy carries an inline SQL comment on the line:
    # bootstrap_sql_before's strip regexes stop at the first comma (G193).
    (111, "Add series_meta Hardcover book list",
     "ALTER TABLE series_meta ADD COLUMN hc_books TEXT"),
    # Gift wishlists. can_see_wishlist lets one viewer of a library see its
    # wishlist as gift ideas and claim items. It is meaningful only while the
    # role is 'viewer', and set_role clears it on any change away from
    # viewer. Added by ALTER; in the MIGRATION_TABLES CREATE it sits after
    # created_at and before the PRIMARY KEY constraint.
    # wishlist_claims is a direct tenant table (household_id is the item's
    # library, stamped at insert). It is read only through
    # wishlist_claims_live, whose predicate is the claim-secrecy rule: only
    # a flagged viewer of the library reads its claims, and owners and
    # members never do. That view is built in get_db(), not from
    # _DIRECT_TENANT_TABLES, because a stock view made first would win.
    # claimed_by cascades, and is never SET NULL: a claim without its
    # claimer could be released by nobody (G146). 113 and 114 are numbered
    # entries *and* identical MIGRATION_TABLES copies, as 104-107 are.
    # No column line in any copy carries an inline SQL comment:
    # bootstrap_sql_before's strip regexes stop at the first comma (G193).
    (112, "Add household_members wishlist access",
     "ALTER TABLE household_members ADD COLUMN can_see_wishlist "
     "INTEGER NOT NULL DEFAULT 0"),
    (113, "Add wishlist claims",
     """CREATE TABLE IF NOT EXISTS wishlist_claims (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id  INTEGER NOT NULL,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    claimed_by    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (item_id)
)"""),
    (114, "Index wishlist claims by household",
     "CREATE INDEX IF NOT EXISTS idx_wishlist_claims_household "
     "ON wishlist_claims(household_id, claimed_by)"),
    # Reading life: user_reads holds one row per read, per user and item. A
    # NULL outcome is an open read; 'finished' and 'dnf' close it. Paused is
    # not an outcome: it is a state of the open read, kept in the summary's
    # reading_status. ended_at is the day a read ended, whatever the outcome.
    # Both dates may be NULL: an undated read. No household_id: a read
    # belongs to its item's household, as a loan does, and is read through
    # user_reads_live (built in get_db()). idx_user_reads_open allows one
    # open read per user and item. 115-118 are numbered entries *and*
    # identical MIGRATION_TABLES copies, as 113-114 are. No column line in
    # any copy carries an inline SQL comment (G193).
    (115, "Add user reads",
     """CREATE TABLE IF NOT EXISTS user_reads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id     INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    started_at  TEXT,
    ended_at    TEXT,
    outcome     TEXT CHECK (outcome IN ('finished','dnf')),
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
)"""),
    (116, "Index user reads by user and item",
     "CREATE INDEX IF NOT EXISTS idx_user_reads_user_item "
     "ON user_reads(user_id, item_id)"),
    (117, "Index user reads by item",
     "CREATE INDEX IF NOT EXISTS idx_user_reads_item ON user_reads(item_id)"),
    (118, "Allow one open read per user and item",
     "CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_open "
     "ON user_reads(user_id, item_id) WHERE outcome IS NULL"),
    # Copy reading_log into user_reads, backfill reads from the summaries,
    # and drop the table (design § 5). It edits the
    # MIGRATION_TABLES copy: the CREATE becomes READING_LOG_RETIRED, and
    # RETIRED_TABLES keeps entry 97 benign on a fresh install.
    (119, "Move the reading log into reads", _retire_reading_log_step),
    # Reading journal: one row per dated update on a read — a date, an
    # optional progress value, optional text. An entry names a read, never a
    # user or an item; the read names both, and reading_entries_live (built
    # in get_db()) inherits its scope from user_reads_live. progress and
    # progress_unit are both set or both NULL: NULL means the entry carries
    # no progress (a note or a quote alone), never "progress in an unknown
    # unit" (G146). The CHECK holds only the unit's vocabulary; the pairing
    # is the journal service's rule (app/services/journal.py, its one writer). 120-121 are numbered entries *and* identical
    # MIGRATION_TABLES copies, as 115-118 are. No column line in any copy
    # carries an inline SQL comment (G193).
    (120, "Add reading entries",
     """CREATE TABLE IF NOT EXISTS reading_entries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    read_id       INTEGER NOT NULL REFERENCES user_reads(id) ON DELETE CASCADE,
    entered_on    TEXT NOT NULL,
    progress      INTEGER,
    progress_unit TEXT CHECK (progress_unit IN ('percent','page','minute')),
    kind          TEXT NOT NULL DEFAULT 'note' CHECK (kind IN ('note','quote')),
    body          TEXT,
    quote_ref     TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
)"""),
    (121, "Index reading entries by read",
     "CREATE INDEX IF NOT EXISTS idx_reading_entries_read "
     "ON reading_entries(read_id, entered_on)"),
    # A feature with no flag row reads as on, and journal is new in the same
    # release, so an upgrade would switch it on for every install — even one
    # that applied Minimal. Start it the way Statistics stands: off where
    # Statistics is off, untouched elsewhere (G135). INSERT OR IGNORE keeps a
    # choice already made. A fresh database has no feature rows, so this is a
    # no-op there; it reads the feature through the profile it applies.
    (122, "Start the reading journal off where Statistics is off",
     """INSERT OR IGNORE INTO settings (key, value)
        SELECT 'feature.journal', '0'
        WHERE EXISTS (SELECT 1 FROM settings
                      WHERE key = 'feature.stats' AND value = '0')"""),
    # Up Next: one ordered queue per reader. No household_id: a row belongs
    # to its item's household, as a read does, and is read through
    # user_up_next_live (built in get_db()), so each library has its own
    # queue. `position` is unique per user by construction, across all their
    # libraries and including hidden rows: a new row takes the highest
    # position plus one, and nothing is renumbered. 123-124 are numbered
    # entries *and* identical MIGRATION_TABLES copies, as 115-118 are. No
    # column line in any copy carries an inline SQL comment (G193).
    (123, "Add the Up Next queue",
     """CREATE TABLE IF NOT EXISTS user_up_next (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id    INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, item_id)
)"""),
    (124, "Index the Up Next queue by item",
     "CREATE INDEX IF NOT EXISTS idx_user_up_next_item ON user_up_next(item_id)"),
    # Hardcover sync v2. A NULL hardcover_read_id means the read is not linked
    # to a Hardcover read. The MIGRATION_TABLES copy of user_reads carries the
    # column too (G1, G109).
    (125, "Link reads to Hardcover",
     "ALTER TABLE user_reads ADD COLUMN hardcover_read_id INTEGER"),
    (126, "Index Hardcover read ids per reader",
     "CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_hardcover "
     "ON user_reads(user_id, hardcover_read_id) "
     "WHERE hardcover_read_id IS NOT NULL"),
    # Saved searches: one reader's named Browse queries in one library. A
    # direct tenant table, read only through saved_searches_live (built in
    # get_db()). household_id has no foreign key, as in the other tenant
    # tables, so membership.delete_household's sweep takes the rows with the
    # library. The unique key leads with user_id: a key that leads with
    # household_id misleads the planner (G180). 127 is a numbered entry *and*
    # an identical MIGRATION_TABLES copy, as 123 is. No column line in either
    # copy carries an inline SQL comment (G193).
    (127, "Add saved searches",
     """CREATE TABLE IF NOT EXISTS saved_searches (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id INTEGER NOT NULL,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         TEXT NOT NULL COLLATE NOCASE,
    query        TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, household_id, name)
)"""),
    # Shelf Fill sessions: one named run of scans onto shelves. Direct tenant
    # tables, read only through fill_sessions_live / fill_entries_live (stock
    # views from _DIRECT_TENANT_TABLES). household_id has no foreign key, as
    # in 127. The id appears in the page address, so AUTOINCREMENT keeps a
    # deleted id from being given out again (G255). A NULL location_id means
    # that shelf was deleted (location_name keeps what it was); a NULL
    # started_by or scanned_by means that user was deleted; a NULL
    # finished_at means the session is open; a NULL item_id or copy_id means
    # the row was deleted or the scan was deferred, and never changes
    # `result`; a NULL resolved_at means a deferred entry is still undecided.
    # The entry's own location, media_type, platform and tags are what the
    # scan used, so Look up again replays them. The unique key leads with
    # session_id, which also serves the per-session reads; nothing leads with
    # household_id (G180). 128-129 are numbered entries *and* identical
    # MIGRATION_TABLES copies, as 127 is. No column line in any copy carries
    # an inline SQL comment (G193).
    (128, "Add Shelf Fill sessions",
     """CREATE TABLE IF NOT EXISTS fill_sessions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id  INTEGER NOT NULL,
    name          TEXT NOT NULL,
    location_id   INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    location_name TEXT NOT NULL,
    media_type    TEXT NOT NULL DEFAULT 'auto',
    platform      TEXT NOT NULL DEFAULT '',
    tags          TEXT NOT NULL DEFAULT '',
    started_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at    TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at   TEXT
)"""),
    (129, "Add Shelf Fill session entries",
     """CREATE TABLE IF NOT EXISTS fill_entries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id  INTEGER NOT NULL,
    session_id    INTEGER NOT NULL REFERENCES fill_sessions(id) ON DELETE CASCADE,
    request_key   TEXT NOT NULL,
    barcode       TEXT NOT NULL,
    location_id   INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    location_name TEXT NOT NULL DEFAULT '',
    media_type    TEXT NOT NULL DEFAULT 'auto',
    platform      TEXT NOT NULL DEFAULT '',
    tags          TEXT NOT NULL DEFAULT '',
    result        TEXT NOT NULL CHECK (result IN ('added', 'moved', 'deferred')),
    item_id       INTEGER REFERENCES items(id) ON DELETE SET NULL,
    copy_id       INTEGER REFERENCES item_copies(id) ON DELETE SET NULL,
    scanned_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    scanned_at    TEXT NOT NULL DEFAULT (datetime('now')),
    resolved_at   TEXT,
    UNIQUE (session_id, request_key)
)"""),
    # Audiobookshelf finishes. abs_finish_id names one finish in one person's
    # Audiobookshelf account; NULL means the read was not imported from there.
    # The MIGRATION_TABLES copy of user_reads carries the column too (G1, G109).
    (130, "Link reads to Audiobookshelf finishes",
     "ALTER TABLE user_reads ADD COLUMN abs_finish_id TEXT"),
    (131, "Index Audiobookshelf finishes per reader",
     "CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_abs_finish "
     "ON user_reads(user_id, abs_finish_id) "
     "WHERE abs_finish_id IS NOT NULL"),
    # Which discs a film comes on, as app/services/disc_format.py spells it.
    # Migration-only, like 56 and 58: the column is NOT in SCHEMA. NULL means
    # unspecified, so no existing row needs a value.
    (132, "Add items disc format", "ALTER TABLE items ADD COLUMN disc_format TEXT"),
    # Whether a disc or tape has been copied to a server, as
    # app/services/digitization.py spells it, and a note about it.
    # Migration-only, like 132. NULL means not done, so no existing row needs
    # a value.
    (133, "Add items digitization", "ALTER TABLE items ADD COLUMN digitization TEXT"),
    (134, "Add items digitization note",
     "ALTER TABLE items ADD COLUMN digitization_note TEXT"),
    # A flag with no row reads as on, so an upgrade would switch digitization
    # on for an install that chose Standard or Minimal (G135). Start it off
    # where Valuation is off, same shape as 55.
    (135, "Start digitization off where Valuation is off",
     """INSERT OR IGNORE INTO settings (key, value)
        SELECT 'feature.digitization', '0'
        WHERE EXISTS (SELECT 1 FROM settings
                      WHERE key = 'feature.valuation' AND value = '0')"""),
    # When a physical copy left the household, why (donated, sold, gifted,
    # replaced or lost), and a note about it. Migration-only, like 47: the
    # columns are in neither CREATE of item_copies, because a fresh install
    # runs these ALTERs too. NULL left_on means the copy is still here, so no
    # existing row needs a value.
    (136, "Add departure date to item copies",
     "ALTER TABLE item_copies ADD COLUMN left_on TEXT"),
    (137, "Add departure reason to item copies",
     "ALTER TABLE item_copies ADD COLUMN left_reason TEXT"),
    (138, "Add departure note to item copies",
     "ALTER TABLE item_copies ADD COLUMN left_note TEXT"),
    # Managed readers: a users row that can never sign in (a child's reading
    # history kept by a guardian). 0 is an ordinary account, so every existing
    # row keeps the default. The MIGRATION_TABLES copy of users carries the
    # column too (G1, G109).
    (139, "Add users managed flag",
     "ALTER TABLE users ADD COLUMN managed INTEGER NOT NULL DEFAULT 0"),
    # Who may act for a managed reader. One row per (reader, guardian), in the
    # reader's library; it leaves with either person or the library by
    # cascade. Identical to its MIGRATION_TABLES copy (G1).
    (140, "Add reader guardians",
     """CREATE TABLE IF NOT EXISTS reader_guardians (
    reader_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    guardian_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (reader_id, guardian_id)
)"""),
    # A guardian's readers, looked up by guardian. Leads with guardian_id,
    # never household_id (G180).
    (141, "Index reader guardians by guardian",
     "CREATE INDEX IF NOT EXISTS idx_reader_guardians_guardian "
     "ON reader_guardians(guardian_id)"),
    # A finish recorded for several people at once. session_key names the
    # submission that made the read; NULL means it was not made by that form.
    # shared is 1 when the book was read together, and 0, an ordinary read, on
    # every existing row. The MIGRATION_TABLES copy of user_reads carries both
    # columns too (G1, G109).
    (142, "Add session key to reads",
     "ALTER TABLE user_reads ADD COLUMN session_key TEXT"),
    (143, "Add shared mark to reads",
     "ALTER TABLE user_reads ADD COLUMN shared INTEGER NOT NULL DEFAULT 0"),
    # One submission makes at most one read per person.
    (144, "Allow one read per user and session key",
     "CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_session "
     "ON user_reads(user_id, session_key) WHERE session_key IS NOT NULL"),
    # Audiobookshelf sends a full date, and SQLite kept it as text in this
    # INTEGER column. The month and day are dropped on purpose (2026-12-23);
    # nothing in Shelf reads them. Every household and Trash included, and
    # updated_at is left alone. Text that names no year stays as it is.
    # `blanks` is every character Python counts as whitespace: SQLite's own
    # trim strips spaces only. The rule is publish_year.leading_year's, spelled
    # out here because an entry must not change when that function does.
    (145, "Store a publication date as its year",
     """WITH blanks(chars) AS (SELECT char(
            9, 10, 11, 12, 13, 28, 29, 30, 31, 32, 133, 160, 5760,
            8192, 8193, 8194, 8195, 8196, 8197, 8198, 8199, 8200, 8201, 8202,
            8232, 8233, 8239, 8287, 12288))
        UPDATE items SET publish_year =
            CAST(substr(ltrim(publish_year, (SELECT chars FROM blanks)), 1, 4) AS INTEGER)
        WHERE typeof(publish_year) = 'text'
          AND ltrim(publish_year, (SELECT chars FROM blanks)) GLOB '[0-9][0-9][0-9][0-9]*'
          AND ltrim(publish_year, (SELECT chars FROM blanks)) NOT GLOB '[0-9][0-9][0-9][0-9][0-9]*'
          AND ltrim(publish_year, (SELECT chars FROM blanks)) NOT GLOB '0000*'"""),
    # The person's own choice to let this library's owners and members see
    # which items they have finished. Per membership, so it covers one library
    # and goes when they leave it. Read only by finished_by_live. In the
    # MIGRATION_TABLES CREATE it sits after can_see_wishlist (G1, G193).
    (146, "Add household_members finished sharing",
     "ALTER TABLE household_members ADD COLUMN share_finished "
     "INTEGER NOT NULL DEFAULT 0"),
    # The packing list of each library (app/services/trip.py, its one writer).
    # A row means "on the list", so an item is on one list at most. A stock
    # tenant view (_DIRECT_TENANT_TABLES) reads it. household_id has no foreign
    # key, as in 127: delete_household sweeps the rows. A numbered entry *and*
    # an identical MIGRATION_TABLES copy (G1).
    (147, "Add the trip list", """CREATE TABLE IF NOT EXISTS trip_items (
    item_id      INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    household_id INTEGER NOT NULL,
    packed       INTEGER NOT NULL DEFAULT 0 CHECK (packed IN (0, 1))
)"""),
    # Off on every upgrade, whatever the profile: the shape of 53, not of 135.
    # An install with a user is an upgrade; a new one gets its row from the
    # profile chosen at setup (G135).
    (148, "Start the trip list off on upgrade",
     """INSERT OR IGNORE INTO settings (key, value)
        SELECT 'feature.trip', '0'
        WHERE EXISTS (SELECT 1 FROM users)"""),
    # The tags of a series (#342): a book that joins the series gets them. A
    # series has no id, so the key is its name, as in series_meta; every write
    # stores it trimmed. app/services/series_defaults.py owns the table.
    # household_id has no foreign key, as in 127: delete_household sweeps the
    # rows. A numbered entry *and* an identical MIGRATION_TABLES copy (G1).
    (149, "Add the tags of a series", """CREATE TABLE IF NOT EXISTS series_tags (
    household_id INTEGER NOT NULL,
    series_name  TEXT NOT NULL COLLATE NOCASE,
    tag_id       INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (household_id, series_name, tag_id)
)"""),
    (150, "Index the tags of a series by tag",
     "CREATE INDEX IF NOT EXISTS idx_series_tags_tag ON series_tags(tag_id)"),
    # A tag that a person took off an item. A sync that puts the item in a
    # series does not give it back (series_defaults.AUTO). No backfill: what
    # was removed before the upgrade is not known.
    (151, "Remember tags removed from an item", """CREATE TABLE IF NOT EXISTS item_tags_removed (
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (item_id, tag_id)
)"""),
    # The default location of a series (#342): a book that joins the series and
    # has no location gets it (series_defaults.give_location). NULL on every
    # row, so an upgrade changes nothing. Placed as hc_books is (111): after it
    # in MIGRATION_TABLES and _COPY_SERIES_META_NEW, and last in
    # _COPY_SERIES_META_OLD, with no comma or comment on the line (G193).
    (152, "Add series_meta default location",
     "ALTER TABLE series_meta ADD COLUMN default_location_id INTEGER "
     "REFERENCES locations(id) ON DELETE SET NULL"),
    # How many pieces a jigsaw puzzle has (#339). Migration-only, like 56.
    # NULL on every row; app.services.puzzles holds the limits.
    (153, "Add items piece count", "ALTER TABLE items ADD COLUMN piece_count INTEGER"),
    # Tokens stay read-only unless their maker says otherwise. A step, not a
    # bare ALTER: some databases already carry the column from a build that
    # added it before it had a number.
    (154, "Add api_tokens write flag", _add_token_can_write),
    # What is in an issue of a magazine or journal (#312). The UNIQUE is only the
    # index on item_id, inside the one statement. AUTOINCREMENT: a form that is
    # still open must never reach another article by the id of a deleted one.
    (155, "Add the contents of an item", """CREATE TABLE IF NOT EXISTS item_contents (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id INTEGER NOT NULL,
    item_id      INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL,
    title        TEXT NOT NULL,
    authors      TEXT,
    pages        TEXT,
    search_text  TEXT NOT NULL,
    UNIQUE (item_id, id)
)"""),
    (156, "Add Kavita ebooks", _add_kavita),
    # What this library borrowed from somebody else (#368). `checkouts` is the
    # other direction. A row with returned_on NULL is a loan that is open; the
    # others are history. The three dates are local days, as checkouts.due_date
    # is. lender '' means "not said". recorded_by NULL means only that the
    # account was deleted (G146). soon_sent_for is the due date that a reminder
    # named already, so a new date is named again. No household_id: a loan
    # belongs to its item's library. app/services/borrowings.py is the only
    # writer. Numbered entries *and* identical MIGRATION_TABLES copies (G1).
    (157, "Add borrowings", """CREATE TABLE IF NOT EXISTS borrowings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    lender        TEXT NOT NULL DEFAULT '',
    borrowed_on   TEXT NOT NULL,
    due_date      TEXT,
    returned_on   TEXT,
    recorded_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    soon_sent_for TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
)"""),
    # One open loan for each item. Two rows that a merge would leave open are
    # refused before the merge writes (routers/items.merge_items).
    (158, "Allow one open borrowing for each item",
     "CREATE UNIQUE INDEX IF NOT EXISTS idx_borrowings_open "
     "ON borrowings(item_id) WHERE returned_on IS NULL"),
    # The same mark as borrowings.soon_sent_for, for what we lent.
    (159, "Add checkouts reminder mark",
     "ALTER TABLE checkouts ADD COLUMN soon_sent_for TEXT"),
)

MIGRATION_TABLES = """
-- Households 1a. Also created by migrations 65 and 66 for upgrades.
CREATE TABLE IF NOT EXISTS households (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS household_members (
    household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role         TEXT NOT NULL CHECK (role IN ('owner', 'member', 'viewer')),
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    can_see_wishlist INTEGER NOT NULL DEFAULT 0,
    share_finished INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (household_id, user_id)
);

-- Single-use invite links (Households 2a). Only the SHA-256 of a token is
-- stored; consumed means used_at IS NOT NULL (used_by and created_by are
-- ON DELETE SET NULL and carry no other meaning, G146).
CREATE TABLE IF NOT EXISTS household_invites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('owner','member','viewer')),
    label TEXT,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL,
    used_at TEXT,
    used_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);

-- Households 2b. Also created by migrations 95 and 96 for upgrades. A
-- user's own reading state and settings; user_item_state has no
-- household_id (the item carries it). The index serves the items cascade
-- and the merge fold, which look rows up by item.
CREATE TABLE IF NOT EXISTS user_item_state (
    user_id                INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id                INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    reading_status         TEXT,
    date_started           TEXT,
    date_finished          TEXT,
    hardcover_user_book_id INTEGER,
    updated_at             TEXT NOT NULL DEFAULT (datetime('now')),
    rating                 INTEGER,
    PRIMARY KEY (user_id, item_id)
);
CREATE INDEX IF NOT EXISTS idx_user_item_state_item ON user_item_state(item_id);

-- Reading life. Also created by migrations 115-118 for upgrades. One row
-- per read; a NULL outcome is an open read, and idx_user_reads_open allows
-- one per user and item. Read through user_reads_live (get_db()).
-- A NULL session_key means the read was not made by the "record a finish"
-- form; shared is 1 when the book was read together, else 0.
CREATE TABLE IF NOT EXISTS user_reads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id     INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    started_at  TEXT,
    ended_at    TEXT,
    outcome     TEXT CHECK (outcome IN ('finished','dnf')),
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    hardcover_read_id INTEGER,
    abs_finish_id TEXT,
    session_key TEXT,
    shared INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_user_reads_user_item ON user_reads(user_id, item_id);
CREATE INDEX IF NOT EXISTS idx_user_reads_item ON user_reads(item_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_open ON user_reads(user_id, item_id) WHERE outcome IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_hardcover ON user_reads(user_id, hardcover_read_id) WHERE hardcover_read_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_abs_finish ON user_reads(user_id, abs_finish_id) WHERE abs_finish_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_session ON user_reads(user_id, session_key) WHERE session_key IS NOT NULL;

-- Reading journal. Also created by migrations 120-121 for upgrades. One row
-- per dated update on a read; read through reading_entries_live (get_db()).
CREATE TABLE IF NOT EXISTS reading_entries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    read_id       INTEGER NOT NULL REFERENCES user_reads(id) ON DELETE CASCADE,
    entered_on    TEXT NOT NULL,
    progress      INTEGER,
    progress_unit TEXT CHECK (progress_unit IN ('percent','page','minute')),
    kind          TEXT NOT NULL DEFAULT 'note' CHECK (kind IN ('note','quote')),
    body          TEXT,
    quote_ref     TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_reading_entries_read ON reading_entries(read_id, entered_on);

-- Up Next. Also created by migrations 123-124 for upgrades. One row per
-- queued item and reader; `position` is unique per user by construction,
-- hidden rows and other libraries included, and nothing is renumbered. Read
-- through user_up_next_live (get_db()).
CREATE TABLE IF NOT EXISTS user_up_next (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id    INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, item_id)
);
CREATE INDEX IF NOT EXISTS idx_user_up_next_item ON user_up_next(item_id);

-- The trip list. Also created by migration 147 for upgrades. One packing list
-- per library; a row means "on the list". Read through trip_items_live.
CREATE TABLE IF NOT EXISTS trip_items (
    item_id      INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    household_id INTEGER NOT NULL,
    packed       INTEGER NOT NULL DEFAULT 0 CHECK (packed IN (0, 1))
);

-- The contents of an issue. Also created by migration 155 for upgrades. One row
-- for each article, in the order of `position`. `search_text` is title and
-- authors as `word_search.fold` leaves them. Read through item_contents_live.
CREATE TABLE IF NOT EXISTS item_contents (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id INTEGER NOT NULL,
    item_id      INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL,
    title        TEXT NOT NULL,
    authors      TEXT,
    pages        TEXT,
    search_text  TEXT NOT NULL,
    UNIQUE (item_id, id)
);

CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key     TEXT NOT NULL,
    value   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, key)
);

-- reading_log: retired by migration 119 (moved into user_reads)
CREATE INDEX IF NOT EXISTS idx_items_reading_status ON items(reading_status);

CREATE TABLE IF NOT EXISTS share_links (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    token      TEXT NOT NULL UNIQUE,
    scope      TEXT NOT NULL DEFAULT 'wishlist',
    label      TEXT,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS valuation_history (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    total_value  REAL NOT NULL,
    priced_count INTEGER NOT NULL,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS price_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id     INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    price       REAL,
    source      TEXT NOT NULL DEFAULT 'isbndb',
    observed_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_price_history_item ON price_history(item_id, observed_at);

CREATE TABLE IF NOT EXISTS borrowers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    UNIQUE(household_id, name)
);

CREATE TABLE IF NOT EXISTS checkouts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    borrower_id   INTEGER NOT NULL REFERENCES borrowers(id),
    checked_out   TEXT NOT NULL DEFAULT (datetime('now')),
    due_date      TEXT,
    checked_in    TEXT,
    notes         TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    lent_by       INTEGER REFERENCES users(id) ON DELETE SET NULL,
    soon_sent_for TEXT
);
CREATE INDEX IF NOT EXISTS idx_checkouts_item ON checkouts(item_id);
CREATE INDEX IF NOT EXISTS idx_checkouts_borrower ON checkouts(borrower_id);

-- Migrations 157 and 158: what this library borrowed. Read through borrowings_live.
CREATE TABLE IF NOT EXISTS borrowings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    lender        TEXT NOT NULL DEFAULT '',
    borrowed_on   TEXT NOT NULL,
    due_date      TEXT,
    returned_on   TEXT,
    recorded_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    soon_sent_for TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_borrowings_open ON borrowings(item_id) WHERE returned_on IS NULL;

CREATE TABLE IF NOT EXISTS item_copies (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id            INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    copy_number        INTEGER NOT NULL,
    location_id        INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    condition          TEXT,
    notes              TEXT,
    acquired_date      TEXT,
    acquisition_source TEXT,
    acquisition_price  REAL CHECK(acquisition_price IS NULL OR acquisition_price >= 0),
    provenance         TEXT,
    copy_barcode       TEXT UNIQUE,
    is_primary         INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0, 1)),
    created_at         TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at         TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(item_id, copy_number)
);
CREATE INDEX IF NOT EXISTS idx_item_copies_item ON item_copies(item_id, copy_number);
CREATE INDEX IF NOT EXISTS idx_item_copies_location ON item_copies(location_id, item_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_item_copies_one_primary
    ON item_copies(item_id) WHERE is_primary = 1;

CREATE TABLE IF NOT EXISTS audit_sessions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    location_id   INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    started_at    TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at   TEXT,
    notes         TEXT,
    scope         TEXT NOT NULL CHECK (scope IN ('location', 'library')),
    location_name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_entries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    INTEGER NOT NULL REFERENCES audit_sessions(id) ON DELETE CASCADE,
    item_id       INTEGER REFERENCES items(id) ON DELETE SET NULL,
    copy_id       INTEGER REFERENCES item_copies(id) ON DELETE SET NULL,
    location_id   INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    raw_code      TEXT NOT NULL,
    result        TEXT NOT NULL,
    copy_specific INTEGER NOT NULL DEFAULT 0 CHECK (copy_specific IN (0, 1)),
    scanned_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_audit_entries_session ON audit_entries(session_id, item_id);

CREATE TABLE IF NOT EXISTS duplicate_dismissals (
    item_a_id  INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    item_b_id  INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (item_a_id, item_b_id),
    CHECK (item_a_id < item_b_id)
);

CREATE INDEX IF NOT EXISTS idx_items_upc ON items(upc);
CREATE UNIQUE INDEX IF NOT EXISTS idx_items_upc_type ON items(household_id, upc, media_type) WHERE upc IS NOT NULL;

CREATE TABLE IF NOT EXISTS item_links (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    item_a_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    item_b_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    link_type TEXT NOT NULL DEFAULT 'format',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(item_a_id, item_b_id)
);
CREATE INDEX IF NOT EXISTS idx_item_links_a ON item_links(item_a_id);
CREATE INDEX IF NOT EXISTS idx_item_links_b ON item_links(item_b_id);

CREATE INDEX IF NOT EXISTS idx_items_hardcover_book ON items(hardcover_book_id);
CREATE INDEX IF NOT EXISTS idx_items_platform ON items(platform);

CREATE TABLE IF NOT EXISTS log_entries (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp  TEXT NOT NULL DEFAULT (datetime('now')),
    level      TEXT NOT NULL,
    module     TEXT,
    message    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log_entries_timestamp ON log_entries(timestamp);
CREATE INDEX IF NOT EXISTS idx_log_entries_level ON log_entries(level);

CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password       TEXT NOT NULL,
    display_name   TEXT,
    role           TEXT NOT NULL DEFAULT 'viewer' CHECK(role IN ('admin','editor','viewer')),
    token_version  INTEGER NOT NULL DEFAULT 1,
    language       TEXT,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at     TEXT NOT NULL DEFAULT (datetime('now')),
    is_server_admin INTEGER NOT NULL DEFAULT 0,
    managed        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS game_platforms (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    slug       TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    sort_order INTEGER DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- media_type is also added via ALTER in MIGRATIONS (39) for upgrades of a
-- database that already has this table; baked in here too (same pattern as
-- series_meta below) because this CREATE runs after the MIGRATIONS loop, so
-- on a fresh database the ALTER is skipped as benign and this line is the
-- only thing that supplies the column. It is an *advisory* scope: NULL means
-- the tag is global, and nothing strips or refuses an out-of-scope
-- association.
CREATE TABLE IF NOT EXISTS tags (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL COLLATE NOCASE,
    media_type TEXT DEFAULT NULL,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(household_id, name COLLATE NOCASE)
);

CREATE TABLE IF NOT EXISTS item_tags (
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (item_id, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_item_tags_tag ON item_tags(tag_id);

-- The tags of a series, and the tags a person took off an item. Also created
-- by migrations 149-151 for upgrades. The first is read through
-- series_tags_live; the second is a child of items and has no view.
CREATE TABLE IF NOT EXISTS series_tags (
    household_id INTEGER NOT NULL,
    series_name  TEXT NOT NULL COLLATE NOCASE,
    tag_id       INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (household_id, series_name, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_series_tags_tag ON series_tags(tag_id);
CREATE TABLE IF NOT EXISTS item_tags_removed (
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (item_id, tag_id)
);

-- The author index (#117b). An index over items.authors, which stays the
-- record: app/services/author_index.py is the only writer, called from the
-- item_write funnel and the boot rebuild. AUTOINCREMENT so an author id freed
-- by garbage collection is never reused by a different person — a kept
-- /browse?author_filter= URL must not silently point at someone else.
CREATE TABLE IF NOT EXISTS authors (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    name_key   TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS item_authors (
    item_id   INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL REFERENCES authors(id) ON DELETE CASCADE,
    position  INTEGER NOT NULL,
    role      TEXT,
    PRIMARY KEY (item_id, position)
);
CREATE INDEX IF NOT EXISTS idx_item_authors_author ON item_authors(author_id);

-- complete/hc_total/hc_missing/hc_checked_at are also added via ALTER in
-- MIGRATIONS (16-19) for upgrades of a database that already has this
-- table; baked in here too (same pattern as users.token_version above) so a
-- brand-new database gets them immediately — on first boot the MIGRATIONS
-- ALTERs run before this script creates the table, so they're no-ops here.
CREATE TABLE IF NOT EXISTS series_meta (
    name          TEXT COLLATE NOCASE,
    household_id INTEGER NOT NULL DEFAULT 1,
    description   TEXT,
    source        TEXT,
    updated_at    TEXT,
    complete      INTEGER DEFAULT NULL,
    hc_total      INTEGER DEFAULT NULL,
    hc_missing    INTEGER DEFAULT NULL,
    hc_checked_at TEXT DEFAULT NULL,
    hc_books      TEXT DEFAULT NULL,
    default_location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    PRIMARY KEY (household_id, name)
);

-- The table is also created by migration 24 for upgrades. Keeping its
-- complete definition here makes the fresh-database path explicit too.
CREATE TABLE IF NOT EXISTS legacy_book_mappings (
    barcode      TEXT PRIMARY KEY,
    isbn13       TEXT NOT NULL,
    confirmed_at TEXT NOT NULL DEFAULT (datetime('now')),
    CHECK(length(barcode) = 17 AND barcode NOT GLOB '*[^0-9]*'),
    CHECK(length(isbn13) = 13
          AND isbn13 NOT GLOB '*[^0-9]*'
          AND substr(isbn13, 1, 3) IN ('978', '979'))
);

-- RomM digital-game availability (#100). `merged`, here and below, is 1 when a
-- merge brought the record from another item: then it is a link and writes nothing.
CREATE TABLE IF NOT EXISTS romm_records (
    romm_id         TEXT PRIMARY KEY,
    item_id         INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    platform_id     TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    merged          INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_romm_records_item
    ON romm_records(item_id);
CREATE INDEX IF NOT EXISTS idx_romm_records_platform
    ON romm_records(platform_id);

-- Komga digital comic/manga availability (#101)
CREATE TABLE IF NOT EXISTS komga_records (
    komga_id       TEXT PRIMARY KEY,
    item_id        INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    library_id     TEXT NOT NULL,
    series_id      TEXT,
    kind           TEXT NOT NULL CHECK(kind IN ('comic', 'manga')),
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at     TEXT NOT NULL DEFAULT (datetime('now')),
    merged         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_komga_records_item
    ON komga_records(item_id);
CREATE INDEX IF NOT EXISTS idx_komga_records_library
    ON komga_records(library_id, kind);

-- Kavita ebooks (#335). One row per Kavita chapter, which is one book. A new
-- title or series name in the file gives the book a new chapter_id, so the path
-- and the hash of the file find it again. chapter_id is NULL while no book in
-- Kavita is known for the row. `sent` is what Kavita sent last (JSON). `adopted`
-- is 1 when the sync did not make the item. app/services/kavita_records.py is
-- the one writer, beside the merge of two items.
CREATE TABLE IF NOT EXISTS kavita_records (
    id             INTEGER PRIMARY KEY,
    chapter_id     INTEGER UNIQUE,
    item_id        INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    library_id     INTEGER NOT NULL,
    series_id      INTEGER NOT NULL,
    file_path      TEXT,
    file_hash      TEXT,
    sent           TEXT,
    adopted        INTEGER NOT NULL DEFAULT 0,
    link_pending   INTEGER NOT NULL DEFAULT 0,
    missing_since  TEXT,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_kavita_records_item
    ON kavita_records(item_id);
CREATE INDEX IF NOT EXISTS idx_kavita_records_path
    ON kavita_records(file_path);
CREATE INDEX IF NOT EXISTS idx_kavita_records_hash
    ON kavita_records(file_hash);

-- Periodical publications and issues (#106)
CREATE TABLE IF NOT EXISTS periodical_publications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    issn        TEXT COLLATE NOCASE,
    publisher   TEXT,
    language    TEXT,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(household_id, issn COLLATE NOCASE)
);
CREATE INDEX IF NOT EXISTS idx_periodical_publications_title
    ON periodical_publications(title COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS periodical_issues (
    item_id             INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    publication_id      INTEGER NOT NULL REFERENCES periodical_publications(id) ON DELETE CASCADE,
    volume              TEXT,
    issue_number        TEXT,
    issue_date          TEXT,
    barcode_ean         TEXT,
    barcode_supplement  TEXT,
    cover_date_label    TEXT,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_periodical_issues_publication
    ON periodical_issues(publication_id, issue_date, issue_number);
CREATE INDEX IF NOT EXISTS idx_periodical_issues_barcode
    ON periodical_issues(barcode_ean, barcode_supplement);

-- Music releases, media, tracks and identifiers (#109)
CREATE TABLE IF NOT EXISTS music_releases (
    item_id                       INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    artist_credit                 TEXT,
    musicbrainz_release_id        TEXT UNIQUE,
    musicbrainz_release_group_id  TEXT,
    release_type                  TEXT,
    release_status                TEXT,
    release_date                  TEXT,
    first_release_date            TEXT,
    country                       TEXT,
    label                         TEXT,
    catalog_number                TEXT,
    packaging                     TEXT,
    media_count                   INTEGER,
    format_summary                TEXT,
    metadata_source               TEXT,
    metadata_updated_at           TEXT
);
CREATE INDEX IF NOT EXISTS idx_music_releases_artist
    ON music_releases(artist_credit COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_music_releases_group
    ON music_releases(musicbrainz_release_group_id);
CREATE INDEX IF NOT EXISTS idx_music_releases_catalog
    ON music_releases(catalog_number COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS music_media (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id     INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    format      TEXT,
    title       TEXT,
    track_count INTEGER,
    UNIQUE(item_id, position)
);
CREATE INDEX IF NOT EXISTS idx_music_media_item ON music_media(item_id);

CREATE TABLE IF NOT EXISTS music_tracks (
    id                         INTEGER PRIMARY KEY AUTOINCREMENT,
    medium_id                  INTEGER NOT NULL REFERENCES music_media(id) ON DELETE CASCADE,
    position                   INTEGER NOT NULL,
    number                     TEXT,
    title                      TEXT NOT NULL,
    artist_credit              TEXT,
    duration_ms                INTEGER,
    musicbrainz_recording_id   TEXT,
    UNIQUE(medium_id, position)
);
CREATE INDEX IF NOT EXISTS idx_music_tracks_medium ON music_tracks(medium_id);
CREATE INDEX IF NOT EXISTS idx_music_tracks_recording ON music_tracks(musicbrainz_recording_id);

CREATE TABLE IF NOT EXISTS music_identifiers (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id          INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    identifier_type  TEXT NOT NULL,
    value            TEXT NOT NULL,
    description      TEXT,
    UNIQUE(item_id, identifier_type, value)
);
CREATE INDEX IF NOT EXISTS idx_music_identifiers_item ON music_identifiers(item_id);
CREATE INDEX IF NOT EXISTS idx_music_identifiers_value
    ON music_identifiers(value COLLATE NOCASE);

-- Named lists and their membership (#125). Also created by migrations 33 and
-- 34 for upgrades; the index lives only here, as item_copies' do.
CREATE TABLE IF NOT EXISTS lists (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    slug       TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS list_items (
    list_id  INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
    item_id  INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    added_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (list_id, item_id)
);
CREATE INDEX IF NOT EXISTS idx_list_items_item ON list_items(item_id);

-- Release radar: series the user watches, and the announced volumes found for
-- them. Also created by migrations 49 and 50 for upgrades. Not in the portable
-- archive (G147): user-owned state that a move to a new server resets.
CREATE TABLE IF NOT EXISTS release_watches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    series_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    checked_at  TEXT,                  -- last pass that got an answer; NULL = never
    check_state TEXT,                  -- NULL | 'ok' | 'not_found'
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS upcoming_releases (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    watch_id        INTEGER NOT NULL REFERENCES release_watches(id) ON DELETE CASCADE,
    hc_book_id      INTEGER NOT NULL,
    title           TEXT NOT NULL,
    authors         TEXT,
    cover_url       TEXT,
    series_position REAL,
    release_date    TEXT,              -- ISO date, or NULL = announced, undated
    notified_at     TEXT,
    reminded_at     TEXT,
    dismissed       INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (watch_id, hc_book_id)
);

-- API tokens: per-user bearer credentials, stored as a hash. Also created by
-- migration 52 for upgrades. Not in the portable archive (G147): credentials
-- belong to the server they were minted on.
CREATE TABLE IF NOT EXISTS api_tokens (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    token_hash   TEXT NOT NULL UNIQUE,
    prefix       TEXT NOT NULL,
    last_used_at TEXT,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    household_id INTEGER REFERENCES households(id) ON DELETE CASCADE,
    can_write    INTEGER NOT NULL DEFAULT 0
);

-- External sign-in identities: one provider account (issuer, subject) per
-- Shelf user per issuer. Server-wide like users. Also created by migration
-- 101 for upgrades. Not in the portable archive (G147). find_user in
-- app/services/identities.py is the only lookup the sign-in path may use.
CREATE TABLE IF NOT EXISTS user_identities (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    issuer       TEXT NOT NULL,
    subject      TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    last_used_at TEXT,
    UNIQUE (issuer, subject),
    UNIQUE (user_id, issuer)
);

-- Borrow requests between libraries: a member of one library asks another
-- library for one of its items. A direct tenant table; household_id is the
-- item's library. Also created by migrations 104-107 for upgrades, which
-- this copy must equal. status carries the state and no NULL does (G146):
-- decided_by NULL on a decided row means the decider's account was deleted,
-- checkout_id NULL on an approved row means the loan row was deleted.
CREATE TABLE IF NOT EXISTS borrow_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id  INTEGER NOT NULL,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    requester_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','approved','declined','cancelled')),
    note          TEXT,
    reply         TEXT,
    decided_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at    TEXT,
    checkout_id   INTEGER REFERENCES checkouts(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_borrow_requests_pending ON borrow_requests(item_id, requester_id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_borrow_requests_household ON borrow_requests(household_id, status);
CREATE INDEX IF NOT EXISTS idx_borrow_requests_requester ON borrow_requests(requester_id);

-- Gift wishlists: a flagged viewer's claim on a wishlist item. A direct
-- tenant table; household_id is the item's library. Read only through
-- wishlist_claims_live (built in get_db()), which shows claims to flagged
-- viewers and never to owners or members. Also created by migrations 113
-- and 114 for upgrades, which this copy must equal. claimed_by cascades:
-- a claim without its claimer could be released by nobody (G146).
CREATE TABLE IF NOT EXISTS wishlist_claims (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id  INTEGER NOT NULL,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    claimed_by    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (item_id)
);
CREATE INDEX IF NOT EXISTS idx_wishlist_claims_household ON wishlist_claims(household_id, claimed_by);

-- Saved searches: one reader's named Browse queries in one library. Read only
-- through saved_searches_live (built in get_db()), which shows a row to its
-- own reader only. Also created by migration 127 for upgrades, which this
-- copy must equal.
CREATE TABLE IF NOT EXISTS saved_searches (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id INTEGER NOT NULL,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         TEXT NOT NULL COLLATE NOCASE,
    query        TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, household_id, name)
);

-- Shelf Fill sessions and their entries. Direct tenant tables, read only
-- through fill_sessions_live / fill_entries_live (built in get_db()). Also
-- created by migrations 128 and 129 for upgrades, which these copies must
-- equal; the NULL meanings are stated above those entries.
CREATE TABLE IF NOT EXISTS fill_sessions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id  INTEGER NOT NULL,
    name          TEXT NOT NULL,
    location_id   INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    location_name TEXT NOT NULL,
    media_type    TEXT NOT NULL DEFAULT 'auto',
    platform      TEXT NOT NULL DEFAULT '',
    tags          TEXT NOT NULL DEFAULT '',
    started_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at    TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at   TEXT
);
CREATE TABLE IF NOT EXISTS fill_entries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id  INTEGER NOT NULL,
    session_id    INTEGER NOT NULL REFERENCES fill_sessions(id) ON DELETE CASCADE,
    request_key   TEXT NOT NULL,
    barcode       TEXT NOT NULL,
    location_id   INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    location_name TEXT NOT NULL DEFAULT '',
    media_type    TEXT NOT NULL DEFAULT 'auto',
    platform      TEXT NOT NULL DEFAULT '',
    tags          TEXT NOT NULL DEFAULT '',
    result        TEXT NOT NULL CHECK (result IN ('added', 'moved', 'deferred')),
    item_id       INTEGER REFERENCES items(id) ON DELETE SET NULL,
    copy_id       INTEGER REFERENCES item_copies(id) ON DELETE SET NULL,
    scanned_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    scanned_at    TEXT NOT NULL DEFAULT (datetime('now')),
    resolved_at   TEXT,
    UNIQUE (session_id, request_key)
);
-- Managed readers' guardians (migrations 140 and 141). One row per
-- (reader, guardian) in the reader's library; household_id carries a foreign
-- key, so the row leaves with its library by cascade.
CREATE TABLE IF NOT EXISTS reader_guardians (
    reader_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    guardian_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (reader_id, guardian_id)
);
CREATE INDEX IF NOT EXISTS idx_reader_guardians_guardian ON reader_guardians(guardian_id);
"""

# The tables MIGRATION_TABLES creates, matched by exact name in
# _is_benign_migration_error. Derived once at import: a test that patches
# MIGRATION_TABLES must patch this too.
_MIGRATION_TABLE_NAMES = frozenset(
    re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", MIGRATION_TABLES)
)


# Last migration that shipped before the loop became atomic (issue #24).
# Only these could have applied their ALTER without recording it, so only
# these may be legitimately replayed.
_PRE_ATOMIC_MAX_VERSION = 21


def _is_benign_migration_error(version: int, exc: sqlite3.OperationalError) -> bool:
    """True for the two ways a migration can fail harmlessly and still count
    as applied. Everything else is a defect in the migration SQL and must
    reach the caller instead of being silently recorded.

    Matching on the message alone is not enough: a typo'd table name produces
    the same "no such table" as a table MIGRATION_TABLES has not created yet,
    and a migration that re-adds an existing base column produces the same
    "duplicate column name" as an interrupted replay. Both are bound here to
    the invariant that actually makes them benign.
    """
    msg = str(exc)
    if "duplicate column name" in msg:
        return version <= _PRE_ATOMIC_MAX_VERSION
    match = re.search(r"no such table: (?:\w+\.)?(\w+)", msg)
    if match:
        # G1: every MIGRATION_TABLES CREATE bakes in the columns its ALTERs
        # add, and it runs after the MIGRATIONS loop — so for the tables it
        # manages the ALTER is redundant by design and recording the version
        # is correct. A table it will not create is a typo or a removed
        # table; recording that would make the divergence permanent.
        # The exception is a table a step retired (RETIRED_TABLES): an entry
        # older than that step meets no such table on a fresh install, where
        # the table never exists, so it has nothing to do.
        # A newer entry naming it is a defect.
        name = match.group(1)
        if name in RETIRED_TABLES:
            return version < RETIRED_TABLES[name]
        return name in _MIGRATION_TABLE_NAMES
    return False


@dataclass(frozen=True)
class KeySpec:
    """One unique key a rebuild changes (Households 1b).

    `pattern` must match the table's stored `CREATE` text exactly once, and
    `replacement` takes its place. `append`, when set, is a table constraint
    added before the closing parenthesis: SQLite stores a column-level
    `UNIQUE` inside the column, and a table-level constraint cannot sit
    between column definitions, so a column key is removed in place and its
    replacement appended. `columns` is the target key, read back from
    `PRAGMA index_info` to decide whether the rebuild already ran.
    `copy_old`/`copy_new` are the literal `MIGRATION_TABLES` fragments for a
    table that has a copy there, so a test fixture can reverse the edit.
    """

    table: str
    columns: tuple[str, ...]
    pattern: str
    replacement: str
    append: str | None = None
    copy_old: str | None = None
    copy_new: str | None = None


def _column_unique(column: str) -> str:
    """A pattern for `<column> TEXT [NOT NULL] UNIQUE`, keeping what follows
    (a `COLLATE NOCASE` stays on the column, where every lookup reads it)."""
    return rf"(\b{column}\s+TEXT\b(?:\s+NOT\s+NULL)?)\s+UNIQUE\b"


#: The MIGRATION_TABLES copies of the three tables a fresh install creates
#: there, before (old) and after (new) their Households 1b key.
_COPY_TAGS_OLD = """CREATE TABLE IF NOT EXISTS tags (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    media_type TEXT DEFAULT NULL,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);"""
_COPY_TAGS_NEW = """CREATE TABLE IF NOT EXISTS tags (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL COLLATE NOCASE,
    media_type TEXT DEFAULT NULL,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(household_id, name COLLATE NOCASE)
);"""

_COPY_BORROWERS_OLD = """CREATE TABLE IF NOT EXISTS borrowers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL
);"""
_COPY_BORROWERS_NEW = """CREATE TABLE IF NOT EXISTS borrowers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    UNIQUE(household_id, name)
);"""

_COPY_SERIES_META_OLD = """CREATE TABLE IF NOT EXISTS series_meta (
    name          TEXT PRIMARY KEY COLLATE NOCASE,
    household_id INTEGER NOT NULL DEFAULT 1,
    description   TEXT,
    source        TEXT,
    updated_at    TEXT,
    complete      INTEGER DEFAULT NULL,
    hc_total      INTEGER DEFAULT NULL,
    hc_missing    INTEGER DEFAULT NULL,
    hc_checked_at TEXT DEFAULT NULL,
    hc_books      TEXT DEFAULT NULL,
    default_location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL
);"""
_COPY_SERIES_META_NEW = """CREATE TABLE IF NOT EXISTS series_meta (
    name          TEXT COLLATE NOCASE,
    household_id INTEGER NOT NULL DEFAULT 1,
    description   TEXT,
    source        TEXT,
    updated_at    TEXT,
    complete      INTEGER DEFAULT NULL,
    hc_total      INTEGER DEFAULT NULL,
    hc_missing    INTEGER DEFAULT NULL,
    hc_checked_at TEXT DEFAULT NULL,
    hc_books      TEXT DEFAULT NULL,
    default_location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    PRIMARY KEY (household_id, name)
);"""

_COPY_PERIODICAL_PUBLICATIONS_OLD = """CREATE TABLE IF NOT EXISTS periodical_publications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    issn        TEXT UNIQUE COLLATE NOCASE,
    publisher   TEXT,
    language    TEXT,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);"""
_COPY_PERIODICAL_PUBLICATIONS_NEW = """CREATE TABLE IF NOT EXISTS periodical_publications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    issn        TEXT COLLATE NOCASE,
    publisher   TEXT,
    language    TEXT,
    household_id INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(household_id, issn COLLATE NOCASE)
);"""


#: The household-1b keys, in migration order. Data, so the migration entries
#: and the test fixtures' reversal read one list.
KEY_SPECS: dict[str, KeySpec] = {
    "items": KeySpec(
        "items", ("household_id", "isbn", "media_type"),
        r"UNIQUE\s*\(\s*isbn\s*,\s*media_type\s*\)",
        "UNIQUE(household_id, isbn, media_type)",
    ),
    "locations": KeySpec(
        "locations", ("household_id", "name"), _column_unique("name"), r"\1",
        append="UNIQUE(household_id, name)",
    ),
    "tags": KeySpec(
        "tags", ("household_id", "name"), _column_unique("name"), r"\1",
        append="UNIQUE(household_id, name COLLATE NOCASE)",
        copy_old=_COPY_TAGS_OLD, copy_new=_COPY_TAGS_NEW,
    ),
    "borrowers": KeySpec(
        "borrowers", ("household_id", "name"), _column_unique("name"), r"\1",
        append="UNIQUE(household_id, name)",
        copy_old=_COPY_BORROWERS_OLD, copy_new=_COPY_BORROWERS_NEW,
    ),
    "series_meta": KeySpec(
        "series_meta", ("household_id", "name"),
        # No NOT NULL: the old TEXT PRIMARY KEY let a legacy row hold a NULL
        # name, and a rebuild that adds the constraint would fail the boot on it.
        r"(\bname\s+TEXT)\s+PRIMARY\s+KEY\b", r"\1",
        append="PRIMARY KEY (household_id, name)",
        copy_old=_COPY_SERIES_META_OLD, copy_new=_COPY_SERIES_META_NEW,
    ),
    "release_watches": KeySpec(
        "release_watches", ("household_id", "series_name"), _column_unique("series_name"), r"\1",
        append="UNIQUE(household_id, series_name COLLATE NOCASE)",
    ),
    "periodical_publications": KeySpec(
        "periodical_publications", ("household_id", "issn"), _column_unique("issn"), r"\1",
        append="UNIQUE(household_id, issn COLLATE NOCASE)",
        copy_old=_COPY_PERIODICAL_PUBLICATIONS_OLD,
        copy_new=_COPY_PERIODICAL_PUBLICATIONS_NEW,
    ),
}


def _has_key(db: sqlite3.Connection, table: str, columns: tuple[str, ...]) -> bool:
    """Does `table` already have a unique key (or primary key) on exactly
    `columns`, in order?"""
    for idx in db.execute(f'PRAGMA index_list("{table}")'):
        if not idx[2] or idx[3] not in ("u", "pk"):
            continue
        cols = tuple(r[2] for r in db.execute(f'PRAGMA index_info("{idx[1]}")'))
        if cols == columns:
            return True
    return False


def _rebuild_key(db: sqlite3.Connection, spec: KeySpec) -> None:
    """Rebuild `spec.table` with one unique key changed, keeping everything else.

    The standard SQLite rebuild, run inside `_apply_callable`'s envelope
    (foreign keys off, `legacy_alter_table` on, one transaction): copy into
    `<table>_new` built from the table's own stored `CREATE` text with one
    clause substituted, drop, rename, re-create the table's indexes from their
    stored `sql`, and restore `sqlite_sequence` so no id is ever reused. Opens
    no connection, sets no pragma, logs nothing.

    Returns without writing when the table is absent (a `MIGRATION_TABLES`
    table on the fresh path, created later with the new key) or already has
    the target key: a second boot, or a fixture built from the new copy.
    """
    table = spec.table
    stored = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    if stored is None or _has_key(db, table, spec.columns):
        return
    sql = stored[0]
    # Rewrite only the head, never a REFERENCES inside the body (a table that
    # references itself keeps pointing at itself after the rename).
    head = re.compile(rf'^\s*CREATE\s+TABLE\s+(?:"{table}"|{table})\s*\(', re.I)
    if not head.search(sql):
        raise RuntimeError(f"rebuild of {table}: unexpected CREATE head")
    new_sql = head.sub(f'CREATE TABLE "{table}_new" (', sql, count=1)
    new_sql, hits = re.subn(spec.pattern, spec.replacement, new_sql, flags=re.I)
    if hits != 1:
        raise RuntimeError(
            f"rebuild of {table}: the key pattern matched {hits} times, expected 1"
        )
    if spec.append:
        body = new_sql.rstrip()
        if not body.endswith(")"):
            raise RuntimeError(f"rebuild of {table}: CREATE does not end in ')'")
        # The comma opens its own line: a final column line that ends in a
        # `--` comment would otherwise swallow it (diff review DR-m4).
        new_sql = body[:-1].rstrip() + f"\n    , {spec.append}\n)"
    indexes = [r[0] for r in db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",
        (table,),
    )]
    seq = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_sequence'").fetchone():
        row = db.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
        seq = row[0] if row else None
    db.execute(new_sql)
    db.execute(f'INSERT INTO "{table}_new" SELECT * FROM "{table}"')
    db.execute(f'DROP TABLE "{table}"')
    db.execute(f'ALTER TABLE "{table}_new" RENAME TO "{table}"')
    for index_sql in indexes:
        db.execute(index_sql)
    if seq is not None:
        cur = db.execute(
            "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = ?", (seq, table)
        )
        if cur.rowcount == 0:
            db.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, seq))


def _apply_callable(db: sqlite3.Connection, version: int, description: str,
                    step: Callable[[sqlite3.Connection], None]) -> bool:
    """Run one Python migration step, and record it, in one transaction.

    For a step that rebuilds a table (Households 1b): the standard SQLite
    rebuild drops a table other tables reference, so it needs foreign keys
    off, and its rename needs `legacy_alter_table` on, or SQLite re-checks
    every view (the TEMP `*_live` ones included) while the table is gone and
    the rename fails. Both pragmas are no-ops inside a transaction, so an
    open one is committed first, and `foreign_keys` is read back before
    anything is written: with it on, `DROP TABLE` would delete every cascade
    child.

    With foreign keys off, nothing enforces them during the step, so the
    step must not create a violation. `PRAGMA foreign_key_check` is read
    before and after; a row in the second set that is not in the first rolls
    the step back. A violation that predates the step passes through: real
    databases carry old orphans, and refusing them would stop the boot.

    Returns False when another runner recorded the version first. Logs
    nothing (G3); the caller logs after this returns. A step's exception is
    never passed to `_is_benign_migration_error`: a `no such table` raised
    inside a step is a defect, not an already-applied entry.
    """
    if db.in_transaction:
        db.commit()
    saved_fk = db.execute("PRAGMA foreign_keys").fetchone()[0]
    saved_legacy = db.execute("PRAGMA legacy_alter_table").fetchone()[0]
    try:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("PRAGMA legacy_alter_table=ON")
        if db.execute("PRAGMA foreign_keys").fetchone()[0]:
            raise RuntimeError(
                f"migration {version}: foreign_keys is still on; a rebuild would "
                "delete every cascade child"
            )
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute(
                "SELECT 1 FROM schema_version WHERE version = ?", (version,)
            ).fetchone():
                db.commit()
                return False
            before = {tuple(r) for r in db.execute("PRAGMA foreign_key_check")}
            step(db)
            new = {tuple(r) for r in db.execute("PRAGMA foreign_key_check")} - before
            if new:
                raise RuntimeError(
                    f"migration {version} created {len(new)} foreign-key "
                    f"violation(s): {sorted(new)[:5]}"
                )
            db.execute(
                "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                (version, description),
            )
            db.commit()
            return True
        except BaseException:
            db.rollback()
            raise
    finally:
        db.execute(f"PRAGMA foreign_keys={'ON' if saved_fk else 'OFF'}")
        db.execute(f"PRAGMA legacy_alter_table={'ON' if saved_legacy else 'OFF'}")


def _backfill_versions(db: sqlite3.Connection) -> tuple[set[int], str]:
    """Detect already-applied migrations in pre-version-tracking databases.

    Returns the applied versions and a log line for the caller to emit later
    (see _run_migrations for why nothing is logged from in here).
    """
    applied = set()
    for version, description, sql in MIGRATIONS:
        if callable(sql):
            # The envelope commits the backfill's open transaction first, then
            # runs and records the step in one of its own. A crash after that
            # leaves a non-empty schema_version, so the next boot takes the
            # normal loop for every entry not yet recorded.
            _apply_callable(db, version, description, sql)
            applied.add(version)
            # Reopen the transaction the envelope committed, so the string
            # entries after it apply and record atomically, as they did
            # before any step existed: an ALTER alone would autocommit ahead
            # of its schema_version row (G16, diff review DR-m2).
            db.execute("BEGIN")
            continue
        try:
            db.execute(sql)
        except sqlite3.OperationalError as e:
            # Already applied, or the table is one MIGRATION_TABLES creates
            # complete below. Anything else is a genuine defect and must not
            # be recorded as applied.
            if not _is_benign_migration_error(version, e):
                raise
        applied.add(version)
        db.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    return applied, f"Backfilled {len(applied)} migration version records"


def _run_migrations(db: sqlite3.Connection) -> list[str]:
    """Apply pending migrations. Returns log lines for the caller to emit.

    Nothing here logs directly, and callers must emit the returned lines only
    after this connection's transaction has committed. SQLiteHandler writes
    every log record to the log_entries table on a *second* connection to this
    same database, so a log call from inside the migration write transaction
    waits out SQLite's full busy timeout and then fails — five pending
    migrations meant ~25s of startup and five tracebacks that looked, to
    anyone upgrading, exactly like a failed migration.
    """
    logs: list[str] = []
    applied = {
        r["version"]
        for r in db.execute("SELECT version FROM schema_version").fetchall()
    }

    if not applied:
        # First run with version tracking — detect already-applied migrations
        applied, backfill_log = _backfill_versions(db)
        logs.append(backfill_log)
    else:
        for version, description, sql in MIGRATIONS:
            if version in applied:
                continue
            if callable(sql):
                if _apply_callable(db, version, description, sql):
                    logs.append(f"Applied migration {version}: {description}")
                continue
            # One transaction per migration, so the schema change and the row
            # that records it commit together or not at all.
            #
            # Without this, a migration's ALTER could land while its
            # schema_version row did not, wedging the database permanently
            # (issue #24). The mechanism is narrower than it looks: under
            # sqlite3's default (legacy) transaction control an implicit
            # transaction is opened before DML only, never before DDL. So an
            # ALTER issued while no transaction was open ran in autocommit and
            # landed alone, while its INSERT opened a transaction that stayed
            # pending until the executescript below — which is why only the
            # *first* pending migration wedged and every later one in the same
            # run rolled back cleanly.
            db.execute("BEGIN IMMEDIATE")
            # Re-read under the write lock. `applied` was sampled before the
            # loop, so it is stale if another runner (a concurrent boot)
            # committed this version while we waited for the lock.
            if db.execute(
                "SELECT 1 FROM schema_version WHERE version = ?", (version,)
            ).fetchone():
                db.commit()
                continue
            try:
                db.execute(sql)
            except sqlite3.OperationalError as e:
                if not _is_benign_migration_error(version, e):
                    raise
                # An earlier interrupted run already applied this ALTER but
                # never recorded it, or MIGRATION_TABLES creates the table
                # complete below. Either way it counts as applied, exactly as
                # _backfill_versions already does.
            db.execute(
                "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                (version, description),
            )
            db.commit()
            logs.append(f"Applied migration {version}: {description}")

    db.executescript(MIGRATION_TABLES)
    # The boot connection built items_live before SCHEMA and the migrations
    # ran; rebuild it before anything below reads through it (D4).
    _rebuild_items_live(db)
    _seed_game_platforms(db)
    retired = _retire_kids_book(db)
    if retired:
        logs.append(retired)
    from app.services import author_index  # deferred, like item_merge above
    built = author_index.rebuild_all(db)
    if built:
        logs.append(built)
    return logs


def _seed_game_platforms(db: sqlite3.Connection) -> None:
    """Seed game_platforms table from config defaults if empty."""
    count = db.execute("SELECT COUNT(*) as c FROM game_platforms").fetchone()["c"]
    if count > 0:
        return
    from app.config import GAME_PLATFORMS
    for i, (slug, name) in enumerate(GAME_PLATFORMS.items()):
        db.execute(
            "INSERT OR IGNORE INTO game_platforms (slug, name, sort_order) VALUES (?, ?, ?)",
            (slug, name, i),
        )


def _retire_kids_book(db: sqlite3.Connection) -> str | None:
    """Rewrite every `kids_book` row to `book` carrying a `Kids` tag.

    Returns one log line for `_run_migrations` to hand to its caller, or
    None when there was nothing to do. Logs nothing itself (G3): this runs
    inside its own write transaction, and a log record would open a second
    connection and wait out the busy timeout.

    **Python rather than a MIGRATIONS entry**, because a collision needs
    `reparent_children`. Splitting one logical operation across SQL and
    Python creates an ordering hazard: on a database that never booted a
    tags-bearing version, an `INSERT INTO item_tags` migration would be
    benign-skipped while the row rewrite ran, leaving books with no Kids tag.

    **It reads the physical items table, not the view** — allowlisted by
    path in `scripts/check_items_live.py` with a reason at each entry. Two
    reasons, and they are different. A trashed row must be rewritten too,
    or it comes back on restore with a media type the write funnel refuses.
    And the twin lookup predicts the row's household's
    `UNIQUE(household_id, isbn, media_type)` collision, so it must see
    trashed rows the constraint still sees (G107).

    **Idempotent.** It short-circuits on zero matching rows before taking
    any lock, so a second boot returns None and changes nothing.

    Two edge cases a user-initiated merge refuses and a boot step cannot,
    because it has nobody to refuse to:

    - **Both rows on loan.** Merge anyway and keep both `checkouts` rows;
      the second becomes visible once the first is checked in.
    - **A trashed twin.** Nothing writes `deleted_at` before this release
      and no `kids_book` row can exist after it, so the pair is
      unreachable. The rule is stated for the Trash plan to inherit rather
      than implemented: the live row of the pair survives, and both live or
      both trashed means the `book` twin survives.

    **What the merge keeps.** The existing book's own columns win — its
    title, notes, value, reading status. What moves across is the child
    records: tags, copies, scan and reading history, loans and list
    memberships. Ownership is the one exception: an owned kids book raises
    an unowned twin to owned, because a one-way rewrite must not quietly
    turn something the user owns into something they merely want.
    """
    if not db.execute(
        "SELECT 1 FROM items WHERE media_type = 'kids_book' LIMIT 1"
    ).fetchone():
        return None

    # A fresh database reaches here with _seed_game_platforms' implicit
    # transaction still open, and BEGIN IMMEDIATE inside one raises.
    if db.in_transaction:
        db.commit()
    db.execute("BEGIN IMMEDIATE")

    # Re-read under the lock: the short-circuit above ran without it (G18).
    rows = db.execute(
        "SELECT id, isbn, upc, owned, household_id FROM items "
        "WHERE media_type = 'kids_book' ORDER BY id"
    ).fetchall()
    # This boot connection has no household of its own, but `reparent_children`
    # reads `copies_live` and `items_live`. So each row's household is set as
    # the scope, inside this transaction, before its merge: the one named
    # exception to "the scope is fixed when the connection opens"
    # (Households 1a, triage R1 / conflict C1). Restored after the loop.
    saved_scope = db.execute("SELECT household_id FROM temp._scope").fetchone()

    from app.services import item_merge  # deferred: it imports item_copies

    rewritten = 0
    merged = 0
    for row in rows:
        household.set_scope(db, row["household_id"])
        # The tag is resolved per household. tags.name is unique per
        # household (COLLATE NOCASE) since Households 1b, and this step runs
        # after every migration, so a `kids` row of this household is reused
        # (its scope never touched) and each household gets its own Kids tag.
        # The `tag_id is None` guard below stays as a backstop.
        db.execute(
            "INSERT OR IGNORE INTO tags (name, household_id) VALUES ('Kids', ?)",
            (row["household_id"],),
        )
        tag_row = db.execute("SELECT id FROM tags_live WHERE name = 'Kids'").fetchone()
        tag_id = tag_row["id"] if tag_row else None
        # Bind NULL as '' so a blank identifier cannot match another blank
        # one. UNIQUE(isbn, media_type) allows a single '' row per type, so
        # read literally an empty-ISBN kids book and an unrelated empty-ISBN
        # book would be "twins" and get irreversibly merged.
        isbn = row["isbn"] or ""
        upc = row["upc"] or ""
        twin = db.execute(
            "SELECT id FROM items WHERE media_type = 'book' AND household_id = ? AND "
            "((? <> '' AND isbn = ?) OR (? <> '' AND upc = ?)) "
            "ORDER BY id LIMIT 1",
            (row["household_id"], isbn, isbn, upc, upc),
        ).fetchone()

        if twin:
            target = twin["id"]
            if row["owned"]:
                # Raise the twin before reparenting, so lists.reparent sees
                # an owned keeper and sheds the wishlist membership it is
                # about to move. Raw UPDATE rather than the write funnel: a
                # trashed twin is invisible to the funnel's view (G96).
                db.execute(
                    "UPDATE items SET owned = 1 WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)", (target,)
                )
            item_merge.reparent_children(db, target, row["id"])
            db.execute("DELETE FROM items WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)", (row["id"],))
            merged += 1
        else:
            target = row["id"]
            # NULLIF collapses a blank identifier to NULL on the way past,
            # so the row stops occupying the one '' slot its type allows.
            db.execute(
                "UPDATE items SET media_type = 'book', "
                "isbn = NULLIF(isbn, ''), upc = NULLIF(upc, '') WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
                (row["id"],),
            )
            rewritten += 1

        if tag_id is not None:
            db.execute(
                "INSERT OR IGNORE INTO item_tags (item_id, tag_id) VALUES (?, ?)",
                (target, tag_id),
            )

    household.set_scope(db, saved_scope[0] if saved_scope else None)
    db.commit()
    return (
        f"Retired kids_book: {rewritten} rewritten, "
        f"{merged} merged into existing books"
    )


def get_setting(db, key: str) -> str:
    """Get a single setting value with env var override.

    Sensitive values stored encrypted in the DB are transparently decrypted.
    """
    from app.config import get_setting_value
    from app.crypto import SENSITIVE_KEYS, decrypt_value, get_encryption_key
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    raw = row["value"] if row else None
    if raw and key in SENSITIVE_KEYS:
        raw = decrypt_value(raw, get_encryption_key(), key_name=key)
    return get_setting_value(key, raw)


def set_setting(db, key: str, value: str) -> None:
    """Write one setting row, replacing any stored value.

    Non-sensitive keys only: this stores `value` as given. A key in
    `crypto.SENSITIVE_KEYS` goes through `routers/settings._upsert_setting`,
    which encrypts it first and then calls this.
    """
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = ?",
        (key, value, value),
    )


def get_all_settings(db) -> dict[str, str]:
    """Get all settings as a dict with env var overrides applied.

    Sensitive values are decrypted before being returned.
    """
    from app.config import get_setting_value
    from app.crypto import SENSITIVE_KEYS, decrypt_value, get_encryption_key
    rows = db.execute("SELECT key, value FROM settings").fetchall()
    secret = get_encryption_key()
    settings = {}
    for r in rows:
        val = r["value"]
        if val and r["key"] in SENSITIVE_KEYS:
            val = decrypt_value(val, secret, key_name=r["key"])
        settings[r["key"]] = val
    return {k: get_setting_value(k, v) for k, v in settings.items()}


def get_game_platforms(db) -> dict[str, str]:
    """Get game platforms as {slug: name} dict, ordered by sort_order then name."""
    rows = db.execute(
        "SELECT slug, name FROM game_platforms ORDER BY sort_order, name"
    ).fetchall()
    return {r["slug"]: r["name"] for r in rows}


def gc_orphaned_series_meta(db, *names: str | None) -> None:
    """Delete series_meta rows for any of the given series names that no
    longer have any item pointing at them (case-insensitive, matching the
    NOCASE collation on both series_meta.name and series_name usage), and
    the tags of such a series with them (`series_defaults.gc`).

    Pass the OLD series name(s) a write just moved items away from — a
    series_meta row can only go orphaned when its name stops being
    referenced, so there's never a reason to GC a brand-new name.

    Call this against the same `db` connection/transaction that performed
    the items UPDATE, and only after that UPDATE has executed. SQLite
    connections see their own uncommitted writes, so this does not need to
    wait for get_db()'s commit-on-exit — but it does need the UPDATE to have
    already run on this connection, or the "still referenced?" check below
    will see stale rows.

    Modeled on the tag GC in app/routers/tags.py's remove_tag().
    """
    seen: set[str] = set()
    for name in names:
        if not name:
            continue
        key = series_names.key(name)
        if not key or key in seen:
            continue
        seen.add(key)
        db.execute(
            f"DELETE FROM series_meta WHERE {series_names.MATCH_SQL.format(col='name')} "
            "AND household_id = (SELECT household_id FROM temp._scope) "
            "AND NOT EXISTS ("
            f"SELECT 1 FROM items WHERE {series_names.MATCH_SQL.format(col='series_name')} "
            "AND household_id = (SELECT household_id FROM temp._scope)"
            ")",
            (key, key),
        )
        series_defaults.gc(db, key)


class NewerDatabaseError(RuntimeError):
    """The database records a migration this release does not have."""

    def __init__(self, found: int, supported: int):
        super().__init__(
            "This database was made by a newer version of Shelf "
            f"(database version {found}; this version supports up to {supported}). "
            "Shelf did not change it. Run the newer version of Shelf again, "
            "or restore a backup made before the upgrade."
        )
        self.found = found
        self.supported = supported


def refuse_newer_schema(conn: sqlite3.Connection) -> None:
    """Raise NewerDatabaseError when `conn` records a migration above MIGRATIONS'.

    Reads only, and leaves `conn` open for the caller. No `schema_version`
    table, or an empty one, passes: that database is new, or older than version
    tracking. A malformed table raises instead of passing.
    """
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
    ).fetchone() is None:
        return
    found = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    if found is None:
        return
    supported = max(version for version, _, _ in MIGRATIONS)
    if found > supported:
        raise NewerDatabaseError(found, supported)


def prepare_database(path: Path | None = None) -> list[str]:
    """Bring the database at `path` (default: the live one) to this release's schema.

    Returns the log lines and logs nothing (G3): SQLiteHandler writes to the
    live database, which a restore is about to replace. Does not refuse a
    newer database; the caller runs `refuse_newer_schema` first.
    """
    with get_db(path) as db:
        db.executescript(SCHEMA)
        migration_logs = _run_migrations(db)
    # Planner statistics (Households 1b, G180). The keys now
    # lead with household_id, and without statistics SQLite reads that index
    # as selective: with one household it then walks every row of it and
    # sorts, where it used to scan a title or date index in order (Browse
    # ~0.02 ms -> ~1.5 ms at 20,000 items). ANALYZE tells it household_id
    # narrows nothing. Measured at 76 ms for 100,000 items and their copies.
    # Only when a migration ran or no statistics exist yet: a second boot of
    # an unchanged database writes nothing (diff review codex M1).
    with get_db(path) as db:
        if migration_logs or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'"
        ).fetchone():
            db.execute("ANALYZE")
    return migration_logs


def init_db():
    # First, because everything below writes. An ordinary connection on purpose:
    # `mode=ro` cannot recover the rollback journal a crash leaves, so it would
    # stop a healthy database, and get_db() sets WAL, which is a write.
    # A missing file is a fresh install, and connecting would create it.
    if DATABASE_PATH.exists():
        with closing(sqlite3.connect(str(DATABASE_PATH))) as conn:
            refuse_newer_schema(conn)
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    COVERS_DIR.mkdir(parents=True, exist_ok=True)
    migration_logs = prepare_database()
    # Only now, with the migration transaction committed and its connection
    # closed, is it safe for SQLiteHandler to open its own connection and
    # write these records to log_entries.
    for line in migration_logs:
        logger.info("%s", line)


class _Connection(sqlite3.Connection):
    """A connection that runs registered callbacks after each successful commit.

    A process cache invalidated inside a transaction can be refilled from the
    pre-commit state before the commit lands; `after_commit` lets the writer
    invalidate again once its rows are visible to other connections.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._after_commit = []

    def commit(self):
        super().commit()
        callbacks, self._after_commit = self._after_commit, []
        for callback in callbacks:
            callback()

    def rollback(self):
        super().rollback()
        self._after_commit = []


def after_commit(conn, callback) -> None:
    """Run `callback` once `conn`'s current transaction commits; drop it on rollback.

    A connection `get_db()` did not open has no hook, so the callback runs now.
    """
    hooks = getattr(conn, "_after_commit", None)
    if hooks is None:
        callback()
    elif callback not in hooks:
        hooks.append(callback)


def commit_hook_pending(conn, callback) -> bool:
    """Whether `callback` is registered and waiting for `conn`'s commit.

    False once it has run, once a `rollback()` has dropped it, and on a
    connection `get_db()` did not open. A writer that gathers several calls of
    one transaction into one callback asks this to tell "same transaction" from
    "a new one".
    """
    return callback in (getattr(conn, "_after_commit", None) or ())


# Direct tenant tables other than items: each carries `household_id` and gets
# a `<table>_live` view in get_db() (Households 1a, T6).
_DIRECT_TENANT_TABLES = (
    "locations", "tags", "borrowers", "series_meta", "share_links",
    "release_watches", "audit_sessions", "valuation_history", "scan_log",
    "periodical_publications", "borrow_requests", "fill_sessions",
    "fill_entries", "reader_guardians", "trip_items", "series_tags",
    "item_contents",
)


def _ident(name: str) -> str:
    """`name` as a quoted SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


def _items_live_sql(conn: sqlite3.Connection) -> str:
    """The body of the `items_live` view for this connection.

    Three jobs. The soft-delete and household seam: live rows of this
    connection's household only. The visibility seam (row 14d): a `private`
    row only where `_scope.sees_private` is 1 (`household.visible_sql`). And
    the personal-state seam (Households 2b,
    D4): the `household.PERSONAL_ITEM_COLUMNS` are the scope user's row
    in `user_item_state`, under the column's own name and in the column's own
    place, so every reader of `items_live` reads its own user's status with no
    edit at the call site. With no user in scope they read NULL: the share
    page and a background connection see nobody's state. The physical
    columns stay on `items`, frozen, and nothing reads them through here.

    **Correlated subqueries, not a `LEFT JOIN`.** T6's probe
    (`.devdocs/plan-households-personal-state-probes/`) read both at 20,000
    items. A view that is itself a join cannot be flattened into the right
    side of an outer join, so each `LEFT JOIN items_live` reader (tag counts,
    the scan log) materialised the whole view: ~31 ms against ~9 ms and
    ~0.1 ms. A view over the one table flattens everywhere, and each
    subquery is a primary-key lookup on `(user_id, item_id)`.

    The column list is read from `PRAGMA table_info(items)` now, once per
    connection with no process cache, so a column a later migration adds
    joins the view on the next connection. On the connection that ran the
    migration it joins when `_run_migrations` rebuilds the view
    (`_rebuild_items_live`).

    Before `user_item_state` exists — the first connection of a fresh install,
    which opens before SCHEMA runs, and an upgrade's boot connection before
    migration 95 — the body is the pre-2b `SELECT *`. Until then the frozen
    columns are the only state there is. A view's body is resolved at use,
    not at creation, so that text is safe before `items` exists too.

    Both bodies take the visibility predicate unconditionally, though
    `items.visibility` arrives only with migration 89. That is safe for the
    same reason: the column is resolved when the view is read, and nothing
    reads `items_live` on a connection whose `items` lacks it — no migration
    step reads the view, and the boot connection rebuilds it after the
    migrations (`_rebuild_items_live`).

    `sees_private` defaults to 1 (no user and no `public_scope()`) on
    purpose: background work, migrations and the boot connection must see
    every row, or a sync would re-create an item it cannot see. Every request
    that serves a person scopes a user or `public_scope()`, and reads 0 where
    it may not see private items (`app/household.py`).
    """
    columns = []
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'user_item_state'"
    ).fetchone():
        columns = [row[1] for row in conn.execute("PRAGMA main.table_info(items)")]
    if not columns:
        return (
            "SELECT * FROM items WHERE deleted_at IS NULL "
            f"AND household_id = {household.SCOPE_SQL} "
            f"AND {household.visible_sql('items')}"
        )
    personal = set(household.PERSONAL_ITEM_COLUMNS)
    select = ", ".join(
        f"(SELECT s.{_ident(name)} FROM user_item_state s WHERE s.item_id = i.id "
        f"AND s.user_id = {household.SCOPE_USER_SQL}) AS {_ident(name)}"
        if name in personal else f"i.{_ident(name)} AS {_ident(name)}"
        for name in columns
    )
    return (
        f"SELECT {select} FROM items i "
        f"WHERE i.deleted_at IS NULL AND i.household_id = {household.SCOPE_SQL} "
        f"AND {household.visible_sql('i')}"
    )


def _rebuild_items_live(conn: sqlite3.Connection) -> None:
    """Re-create this connection's `items_live` from the schema as it is now.

    For the boot connection, after the migrations: it built its view before
    SCHEMA and the migrations ran, so its column list (or its pre-2b
    `SELECT *`) is stale. DDL, so it opens no transaction (G16).
    """
    conn.execute("DROP VIEW IF EXISTS temp.items_live")
    conn.execute(f"CREATE TEMP VIEW items_live AS {_items_live_sql(conn)}")


@contextmanager
def get_db(path: Path | None = None):
    """Open the database at `path`, or the live one, and commit on success."""
    # Resolved here, not as a default argument: tests patch DATABASE_PATH.
    conn = sqlite3.connect(str(DATABASE_PATH if path is None else path), factory=_Connection)
    conn.row_factory = sqlite3.Row
    # The Browse language filter and series sort call these, so the menu and the
    # filter, and Browse and the Series page, cannot disagree. Never use them in
    # a view, index or schema object: a backup opened without get_db() would not
    # have them.
    conn.create_function("book_lang_key", 1, national.book_lang_key, deterministic=True)
    conn.create_function("series_sort_text", 2, series_number.sort_text, deterministic=True)
    word_search.register(conn)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    # The soft-delete read seam, and since Households 2b the personal-state
    # seam too. Every read of items in app/ goes through this view rather than
    # the physical table (scripts/check_items_live.py is the gate); writes keep
    # hitting items. `_items_live_sql` says what the view selects.
    #
    # TEMP, not persistent: backups are taken with VACUUM INTO, which copies
    # the whole persistent schema, and the restore validator in
    # app/services/db_restore.py refuses any uploaded database that contains a
    # view — so a persistent items_live would make every backup taken after it
    # shipped unrestorable through Shelf's own UI.
    #
    # The trade: a connection that bypasses get_db() has no view and fails with
    # "no such table: items_live". That is loud, which is the point.
    conn.execute(f"CREATE TEMP VIEW IF NOT EXISTS items_live AS {_items_live_sql(conn)}")
    # The same seam for physical copies. A copy is live only if it is not
    # trashed, its item is not trashed, AND it has not left the household. The
    # item's state is why this one joins the items relation where items_live
    # does not have to. That join is the
    # design decision: trashing an item then needs no write to its copies at
    # all, and the readers that never look at the item — Shelf Fill's
    # per-location totals, apply_copy_order, _append_copy_position — stop
    # counting a trashed item's copies with no per-site predicate. One choke
    # point, not twenty (G29, restated in G105).
    #
    # Same TEMP reasoning as above: a persistent view would ride into every
    # VACUUM INTO backup and make it unrestorable. `c.*` rather than a column
    # list, so a later ALTER TABLE item_copies needs no change here. Resolved
    # at use, not at creation, so this is safe before SCHEMA has run, and on an
    # upgrade's boot connection before migration 136 has added `left_on`: no
    # migration reads this view, and `_retire_kids_book` runs after them all.
    #
    # A copy that left (`left_on` set) is history, not Trash: it has no
    # `deleted_at`, so Trash never lists or purges it, and it is hidden here so
    # that every reader of live copies stops counting it at once. The item
    # page reads departed copies through `item_copies.departed_for_item`.
    #
    # It takes the item visibility predicate on its items join (row 14d), so a
    # private item's copies are hidden wherever the item is. Same open default
    # as items_live: sees_private is 1 with no user in scope, on purpose.
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS copies_live AS "
        "SELECT c.* FROM item_copies c JOIN items i ON i.id = c.item_id "
        "WHERE c.deleted_at IS NULL AND i.deleted_at IS NULL "
        "AND c.left_on IS NULL "
        f"AND i.household_id = {household.SCOPE_SQL} "
        f"AND {household.visible_sql('i')}"
    )
    # The tenant views (Households 1a). One per tenant table, each scoped to
    # this connection's household through `temp._scope`, so a connection with
    # no household reads nothing. TEMP for the same reason as the two above,
    # and resolved at use. They filter on household only, never on
    # `deleted_at` (decision 10): a trashed item's loans, tags and history are
    # still its household's. scripts/check_items_live.py maps each table to
    # its view and refuses a physical read.
    for table in _DIRECT_TENANT_TABLES:
        conn.execute(
            f"CREATE TEMP VIEW IF NOT EXISTS {table}_live AS "
            f"SELECT * FROM {table} WHERE household_id = {household.SCOPE_SQL}"
        )
    # Inherited: a loan belongs to its item's household, trashed item or not.
    # A private item's loans are hidden where the item is (row 14d, R5), so a
    # loan list cannot name it; the same open default applies.
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS checkouts_live AS "
        "SELECT c.* FROM checkouts c JOIN items i ON i.id = c.item_id "
        f"WHERE i.household_id = {household.SCOPE_SQL} "
        f"AND {household.visible_sql('i')}"
    )
    # The other direction, what this library borrowed: the same rule, so a
    # trashed item keeps its loan and a private one's is hidden with it.
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS borrowings_live AS "
        "SELECT b.* FROM borrowings b JOIN items i ON i.id = b.item_id "
        f"WHERE i.household_id = {household.SCOPE_SQL} "
        f"AND {household.visible_sql('i')}"
    )
    # Reads (reading life): the scope user's own reads, on items of the scope
    # household that are not trashed and that this connection may see. With
    # no user in scope `r.user_id = NULL` matches nothing, so a share page or
    # a background connection reads no one's reads. Trash writes nothing to
    # reads; this view hides them with the item. Inherited, like
    # checkouts_live: user_reads has no household_id.
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS user_reads_live AS "
        "SELECT r.* FROM user_reads r JOIN items i ON i.id = r.item_id "
        f"WHERE r.user_id = {household.SCOPE_USER_SQL} "
        f"AND i.household_id = {household.SCOPE_SQL} "
        "AND i.deleted_at IS NULL "
        f"AND {household.visible_sql('i')}"
    )
    # Reading journal entries: inherited through user_reads_live, like it: no
    # user, household or item column of its own. An entry shows exactly when
    # its read does — the scope user's own, on a live item this connection
    # may see — so with no user in scope this view is empty too (G187).
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS reading_entries_live AS "
        "SELECT e.* FROM reading_entries e JOIN user_reads_live r ON r.id = e.read_id"
    )
    # Up Next: the scope user's own queue, on items of the scope household
    # that are not trashed and that this connection may see. The same four
    # predicates as user_reads_live; with no user in scope it is empty (G187).
    # Trash writes nothing to the queue; this view hides a row with its item.
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS user_up_next_live AS "
        "SELECT u.* FROM user_up_next u JOIN items i ON i.id = u.item_id "
        f"WHERE u.user_id = {household.SCOPE_USER_SQL} "
        f"AND i.household_id = {household.SCOPE_SQL} "
        "AND i.deleted_at IS NULL "
        f"AND {household.visible_sql('i')}"
    )
    # Gift claims (gift wishlists). The invariant: owners and members never
    # read a claim, and with no user in scope the view is empty. A claim is
    # visible only to a person who is, in this library, a viewer whose
    # can_see_wishlist flag is set. The person is the actor: a guardian
    # reading as a managed reader reads their own claims, never the reader's. The role test is here, not only in
    # membership.set_role, so a stray flag on an owner or member row opens
    # nothing. sees_private is deliberately not consulted: its open default
    # (1 with no user) must not open this view (G187). Under public_scope()
    # a flagged viewer still in scope reads the claims they are entitled to;
    # no public surface reads this view.
    # Not a stock view from _DIRECT_TENANT_TABLES: each stock view is
    # CREATE TEMP VIEW IF NOT EXISTS, so one made first would silently win
    # over this one and show every claim to the whole household.
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS wishlist_claims_live AS "
        "SELECT c.* FROM wishlist_claims c "
        f"WHERE c.household_id = {household.SCOPE_SQL} "
        "AND EXISTS (SELECT 1 FROM household_members m "
        "WHERE m.household_id = c.household_id "
        f"AND m.user_id = {household.ACTOR_SQL} "
        "AND m.role = 'viewer' AND m.can_see_wishlist = 1)"
    )
    # Who has finished an item: the one view that shows another person's
    # status, and only the pair (item, person). It follows the status, not
    # the history: a Read set back to something else must take the name away,
    # and a finished read outlives that. A row needs both sides: the person
    # named is in this library and turned `share_finished` on there, and the
    # signed-in person (`ACTOR_SQL`, also while they read as a managed
    # reader) is an owner or member of it. `sees_private = 1` alone is
    # not enough, because it is also 1 with no user (G187); together with the
    # role test it keeps share pages and API tokens (`public_scope()`) out.
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS finished_by_live AS "
        "SELECT st.item_id, st.user_id FROM user_item_state st "
        "JOIN items i ON i.id = st.item_id "
        "JOIN household_members s ON s.household_id = i.household_id "
        "AND s.user_id = st.user_id AND s.share_finished = 1 "
        "WHERE st.reading_status = 'read' AND i.deleted_at IS NULL "
        f"AND i.household_id = {household.SCOPE_SQL} "
        f"AND {household.SEES_PRIVATE_SQL} = 1 "
        "AND EXISTS (SELECT 1 FROM household_members m "
        "WHERE m.household_id = i.household_id "
        f"AND m.user_id = {household.ACTOR_SQL} "
        "AND m.role IN ('owner', 'member'))"
    )
    # Saved searches: the actor's own (the signed-in person, even while they
    # read as a managed reader), in the scope household. With no user in
    # scope it is empty (G187). Not in _DIRECT_TENANT_TABLES, for the
    # same reason as wishlist_claims: the stock view, made first, would win
    # and show every member's searches to the whole library.
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS saved_searches_live AS "
        "SELECT s.* FROM saved_searches s "
        f"WHERE s.household_id = {household.SCOPE_SQL} "
        f"AND s.user_id = {household.ACTOR_SQL}"
    )
    # Global rows, visible where at least one of this household's items uses
    # them. Authors stay global: an author is not a household's. Only a
    # visible item counts as a use (row 14d, R5): an author whose every item
    # here is private is hidden where those items are.
    conn.execute(
        "CREATE TEMP VIEW IF NOT EXISTS authors_live AS "
        "SELECT a.* FROM authors a WHERE EXISTS ("
        "SELECT 1 FROM item_authors ia JOIN items i ON i.id = ia.item_id "
        f"WHERE ia.author_id = a.id AND i.household_id = {household.SCOPE_SQL} "
        f"AND {household.visible_sql('i')})"
    )
    # The household scope (Households 1a): the ambient household, copied into
    # this connection's TEMP `_scope` once, now. A `household_scope()` entered
    # later does not reach this connection (app/household.py).
    household.open_scope(conn)
    private_guard.install(conn)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
