"""Portable library archive — the export: assembles an archive file from this
instance's database. It reads the database and writes only the zip.
"""
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from app import config
from app import household
from app import version
from app.services import archive_format
from app.services import archive_tmp
from app.services import borrowings
from app.services import item_contents
from app.services import journal
from app.services import lists
from app.services import series_defaults


def archive_tmp_path() -> Path:
    """A fresh, unpredictable, exclusively created `shelf_archive_*.zip` in
    DATA_DIR, one per call (`archive_tmp.new_tmp_zip`). The caller owns the
    file and deletes it."""
    return archive_tmp.new_tmp_zip("shelf_archive_")


def _tags_by_item(db) -> dict[int, list[str]]:
    """Map real item id -> list of tag names, NOCASE-sorted."""
    rows = db.execute(
        "SELECT item_tags.item_id AS item_id, tags.name AS name "
        "FROM item_tags JOIN tags_live tags ON tags.id = item_tags.tag_id "
        "ORDER BY item_tags.item_id, tags.name COLLATE NOCASE"
    ).fetchall()
    out: dict[int, list[str]] = {}
    for r in rows:
        out.setdefault(r["item_id"], []).append(r["name"])
    return out




def _copies_by_item(db) -> dict[int, list[dict]]:
    """Map real item id -> list of copy dicts, in copy_number/id order —
    one grouped query for the whole export, mirroring `_tags_by_item` so
    `_build_items` stays free of an N+1 over item_copies.

    Reads the item_copies table directly, not its live view, so a trashed
    item's trashed copies are exported too (allowlisted in
    scripts/check_items_live.py — the portable archive carries Trash). A
    trashed copy is already demoted (`is_primary = 0`, stamped in the same
    statement that trashes it), so it is exported exactly as stored. A copy
    that has left is exported the same way, with its date, reason and note.

    Each copy dict carries `deleted_at` **beside** the fields built from
    `_COPY_FIELDS`, not inside that tuple, because the reader does not copy
    the value as given: `archive_reader._valid_deleted_at` turns a date it
    cannot trust into "now". The tuple does not feed the copy funnels, which
    refuse `deleted_at` and the three `left_*` names alike:
    `archive_apply._import_copies` names the columns it writes, and replays
    Trash and departures through `trash_copy` and `depart_copy`.
    """
    rows = db.execute(
        "SELECT c.item_id AS item_id, "
        "c.copy_number AS copy_number, "
        "locations.name AS location, "
        "c.is_primary AS is_primary, "
        "c.position_order AS position_order, "
        "c.condition AS condition, "
        "c.acquired_date AS acquired_date, "
        "c.acquisition_source AS acquisition_source, "
        "c.acquisition_price AS acquisition_price, "
        "c.provenance AS provenance, "
        "c.notes AS notes, "
        "c.copy_barcode AS copy_barcode, "
        "c.left_on AS left_on, "
        "c.left_reason AS left_reason, "
        "c.left_note AS left_note, "
        "c.deleted_at AS deleted_at "
        "FROM item_copies c JOIN items i ON i.id = c.item_id "
        "AND i.household_id = (SELECT household_id FROM temp._scope) "
        "LEFT JOIN locations_live locations "
        "ON locations.id = c.location_id "
        "ORDER BY c.item_id, c.copy_number, c.id"
    ).fetchall()
    out: dict[int, list[dict]] = {}
    for r in rows:
        copy = {field: r[field] for field in archive_format._COPY_FIELDS}
        copy["deleted_at"] = r["deleted_at"]
        out.setdefault(r["item_id"], []).append(copy)
    return out


def _build_items(db) -> tuple[list[dict], dict[int, int], list[tuple[str, Path]]]:
    """Assemble the items array plus the real->archive id map and the list
    of (zip arcname, source path) cover files to copy in.

    Archive-local ids are assigned sequentially in real-id order — they
    exist only so reads/checkouts can reference items within the
    archive; they are not preserved on import.

    Reads the items table directly, not its live view, so a trashed item
    is exported too (allowlisted in scripts/check_items_live.py — the
    portable archive carries Trash). `id_map` is built from these rows, so
    a trashed item's tags, reads and checkouts follow it into the
    archive with no edit of their own.

    The personal fields (`household.PERSONAL_ITEM_COLUMNS`) are the
    exporting user's: the physical row's own values are the frozen
    pre-upgrade copies, so each is replaced by the scope user's
    `user_item_state` value, read by a `LEFT JOIN` keyed on the scope user
    (Households 2b, D10). A trashed item's state rides with it. With no
    user in scope, or no row for that user, the personal fields export as null.
    The archive carries one person's reading state — except
    `hardcover_user_book_id`, which always exports as null: it is bound to
    one Hardcover account, and the archive cannot say which.

    `visibility` is exported beside `_ITEM_COLUMNS`, not in it: `insert_item`
    refuses the key, and the create path maps that tuple onto it. The read
    stays an owner's read of the physical table with no visibility predicate
    (G187) — the export routes are owner-only, and an owner sees private items.
    """
    personal = ", ".join(
        f"s.{col} AS personal_{col}" for col in household.PERSONAL_ITEM_COLUMNS
    )
    rows = db.execute(
        f"SELECT i.*, {personal}, locations.name AS location_name, "
        f"{lists.WISHLISTED_SQL} AS wishlisted "
        "FROM items i LEFT JOIN user_item_state s ON s.item_id = i.id "
        f"AND s.user_id = {household.SCOPE_USER_SQL} "
        "LEFT JOIN locations_live locations ON locations.id = i.location_id "
        "WHERE i.household_id = (SELECT household_id FROM temp._scope) "
        "ORDER BY i.id"
    ).fetchall()
    tags_map = _tags_by_item(db)
    copies_map = _copies_by_item(db)
    contents_map = item_contents.for_archive(db)

    id_map: dict[int, int] = {}
    items: list[dict] = []
    cover_files: list[tuple[str, Path]] = []

    for archive_id, row in enumerate(rows, start=1):
        real_id = row["id"]
        id_map[real_id] = archive_id

        obj = {"id": archive_id}
        for col in archive_format._ITEM_COLUMNS:
            obj[col] = row[col]
        for col in household.PERSONAL_ITEM_COLUMNS:
            obj[col] = row[f"personal_{col}"]
        # A Hardcover user-book id names an entry in one Hardcover account's
        # library (#285), and nothing in the archive says which account. The
        # key stays, as null — the format's "no value" — and the link is
        # recovered on the recipient's next push or export.
        obj["hardcover_user_book_id"] = None
        # `wishlisted` and `deleted_at` are deliberately not in
        # _ITEM_COLUMNS. That whitelist is what apply_plan maps onto
        # insert_item/update_item_fields, and both write funnels refuse a
        # `deleted_at` key by name whatever its value — adding it to the
        # whitelist would fail every archive import. `wishlisted` instead
        # reaches the funnel as its own virtual field; `deleted_at` is
        # replayed on import through the Trash funnels instead (apply_plan).
        obj["wishlisted"] = bool(row["wishlisted"])
        obj["deleted_at"] = row["deleted_at"]
        obj["visibility"] = row["visibility"]
        obj["location"] = row["location_name"]
        obj["tags"] = tags_map.get(real_id, [])
        obj["copies"] = copies_map.get(real_id, [])
        if real_id in contents_map:
            obj["contents"] = contents_map[real_id]

        if row["cover_path"]:
            src = config.COVERS_DIR / f"{real_id}.jpg"
            if src.is_file():
                arcname = f"covers/{archive_id}.jpg"
                obj["cover"] = arcname
                cover_files.append((arcname, src))
            # else: cover_path is set but the file is missing on disk —
            # export cleanly with no "cover" key, per acceptance criteria.

        items.append(obj)

    return items, id_map, cover_files


def _fetch_locations(db) -> list[dict]:
    """Every location as a tree node: its full path `name`, its own `label`,
    its parent's full path (`None` for a root) and its `sort_order`.

    A row with no `label` (one inserted outside the tree helpers) exports its
    name as its label, which is what migration 29 did for every row it found.
    """
    rows = db.execute(
        "SELECT l.name, l.label, l.sort_order, p.name AS parent_name "
        "FROM locations_live l "
        "LEFT JOIN locations_live p ON p.id = l.parent_id "
        "ORDER BY l.sort_order, l.name COLLATE NOCASE"
    ).fetchall()
    return [{"name": r["name"], "label": r["label"] or r["name"],
             "parent": r["parent_name"], "sort_order": r["sort_order"]}
            for r in rows]


def _fetch_game_platforms(db, items: list[dict]) -> list[dict]:
    """The registry entries for exactly the platforms the exported items use
    — trashed items included, since they are exported too. Not the whole
    table: `game_platforms` is instance-global, and one library's archive has
    no business carrying another library's platforms (G147). Read directly,
    because the table has no household column and no `_live` view."""
    slugs = sorted({
        p.strip() for p in (item.get("platform") for item in items)
        if isinstance(p, str) and p.strip()
    })
    if not slugs:
        return []
    marks = ", ".join("?" * len(slugs))
    rows = db.execute(
        f"SELECT slug, name, sort_order FROM game_platforms WHERE slug IN ({marks}) "
        "ORDER BY sort_order, name",
        slugs,
    ).fetchall()
    return [{"slug": r["slug"], "name": r["name"], "sort_order": r["sort_order"] or 0}
            for r in rows]


def _fetch_tags(db) -> list[dict]:
    # `media_type` is emitted on every tag, null for a globally-scoped one,
    # so a reader never has to distinguish "absent" from "global" — they are
    # the same answer and always will be. The key needed no format bump when
    # it was added: it is additive and an older Shelf ignores it.
    rows = db.execute(
        "SELECT name, media_type FROM tags_live ORDER BY name COLLATE NOCASE"
    ).fetchall()
    return [{"name": r["name"], "media_type": r["media_type"]} for r in rows]


def _fetch_borrowers(db) -> list[dict]:
    rows = db.execute("SELECT name FROM borrowers_live ORDER BY name COLLATE NOCASE").fetchall()
    return [{"name": r["name"]} for r in rows]


def _fetch_series(db) -> list[dict]:
    rows = db.execute(
        "SELECT m.name, m.description, m.source, m.complete, m.hc_total, m.hc_missing, "
        "m.hc_checked_at, m.updated_at, l.name AS default_location FROM series_meta_live m "
        "LEFT JOIN locations_live l ON l.id = m.default_location_id ORDER BY m.name COLLATE NOCASE"
    ).fetchall()
    # `tags` and `default_location` needed no format bump: an older Shelf ignores them.
    return series_defaults.with_tags(db, [dict(r) for r in rows])


def _fetch_reads(db, id_map: dict[int, int]) -> list[dict]:
    rows = db.execute(
        "SELECT r.id AS id, r.item_id AS item_id, r.started_at AS started_at, r.ended_at AS ended_at, "
        "r.outcome AS outcome, r.created_at AS created_at, r.shared AS shared "
        # The physical tables, scoped: a trashed item's reads ride with it,
        # as the archive carries Trash. Only the exporting user's reads: the
        # archive carries one person's history (Households 2b, D10).
        "FROM user_reads r JOIN items i ON i.id = r.item_id "
        "WHERE i.household_id = (SELECT household_id FROM temp._scope) "
        f"AND r.user_id = {household.SCOPE_USER_SQL} ORDER BY r.id"
    ).fetchall()
    # Each read's journal entries, oldest first, from one query keyed on
    # these reads (plan R7): the exporting user's alone, Trash included.
    entries = journal.entries_for_reads(db, [r["id"] for r in rows])
    out = []
    for r in rows:
        archive_item_id = id_map.get(r["item_id"])
        if archive_item_id is None:
            continue  # shouldn't happen (FK-enforced), but stay defensive
        out.append({
            "item_id": archive_item_id,
            "started_at": r["started_at"],
            "ended_at": r["ended_at"],
            "outcome": r["outcome"],
            "created_at": r["created_at"],
            # Present only on a shared read. `session_key` is not exported.
            **({"shared": 1} if r["shared"] == 1 else {}),
            "entries": entries.get(r["id"], []),
        })
    return out


def _fetch_checkouts(db, id_map: dict[int, int]) -> list[dict]:
    rows = db.execute(
        "SELECT checkouts.item_id AS item_id, borrowers.name AS borrower, "
        "checkouts.checked_out, checkouts.due_date, checkouts.checked_in, "
        "checkouts.notes, checkouts.created_at "
        "FROM checkouts_live checkouts JOIN borrowers_live borrowers "
        "ON borrowers.id = checkouts.borrower_id "
        "ORDER BY checkouts.id"
    ).fetchall()
    out = []
    for r in rows:
        archive_item_id = id_map.get(r["item_id"])
        if archive_item_id is None:
            continue
        out.append({
            "item_id": archive_item_id,
            "borrower": r["borrower"],
            "checked_out": r["checked_out"],
            "due_date": r["due_date"],
            "checked_in": r["checked_in"],
            "notes": r["notes"],
            "created_at": r["created_at"],
        })
    return out


def _fetch_borrowings(db, id_map: dict[int, int]) -> list[dict]:
    return [{**loan, "item_id": id_map[loan["item_id"]]}
            for loan in borrowings.for_archive(db) if loan["item_id"] in id_map]


def _fetch_valuation_history(db) -> list[dict]:
    rows = db.execute(
        "SELECT total_value, priced_count, created_at FROM valuation_history_live ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]


def build_archive(db) -> Path:
    """Assemble a portable library archive zip in this call's own
    archive_tmp_path() and return its path; the caller deletes it. A build
    that fails removes its file. (The DB backup, settings.py's
    _vacuum_backup, does the same with its own names: backup_tmp.)
    """
    items, id_map, cover_files = _build_items(db)
    library = {
        "items": items,
        "locations": _fetch_locations(db),
        "tags": _fetch_tags(db),
        "borrowers": _fetch_borrowers(db),
        "series": _fetch_series(db),
        "reads": _fetch_reads(db, id_map),
        "checkouts": _fetch_checkouts(db, id_map),
        "borrowings": _fetch_borrowings(db, id_map),
        "valuation_history": _fetch_valuation_history(db),
        "game_platforms": _fetch_game_platforms(db, items),
    }

    # The scope's own library name (G174: this request's connection). No row
    # means no key (G87: absent is not empty).
    lib_row = db.execute(
        "SELECT name FROM households WHERE id = " + household.SCOPE_SQL
    ).fetchone()

    manifest = {
        "format": archive_format.FORMAT_NAME,
        "version": archive_format.FORMAT_VERSION,
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        # Already loaded at start-up, so nothing is read or logged while this
        # connection is open.
        "app_version": version.current().label,
        **({"library": lib_row["name"]} if lib_row else {}),  # additive, no version bump
        "counts": {
            "items": len(library["items"]),
            "covers": len(cover_files),
            "locations": len(library["locations"]),
            "tags": len(library["tags"]),
            "borrowers": len(library["borrowers"]),
            "series": len(library["series"]),
            "reads": len(library["reads"]),
            "checkouts": len(library["checkouts"]),
            "borrowings": len(library["borrowings"]),
            "valuation_history": len(library["valuation_history"]),
        },
    }

    path = archive_tmp_path()
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
            zf.writestr("library.json", json.dumps(library, indent=2))
            for arcname, src in cover_files:
                zf.write(src, arcname)
    except BaseException:
        path.unlink(missing_ok=True)
        raise

    return path
