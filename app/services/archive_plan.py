"""Portable library archive — the import planner and the matching it rests on:
classifies what an import would do, with no writes. `plan_archive` is its
public entry; the rest is the lookups and preflights `apply_plan` shares.
"""
from typing import NamedTuple

from app import config
from app import household, i18n
from app.database import get_game_platforms
from app.services import archive_format
from app.services import archive_reader
from app.services import disc_format
from app.services import isbn as isbn_svc
from app.services import item_write
from app.services import rating as rating_svc


def _platform_decision(item: dict, known: set[str], archived: dict[str, dict],
                       may_create: bool) -> tuple[str, str | None, str | None]:
    """What importing `item` needs from the game-platform registry, as
    `(action, slug, reason)`. No DB access: `known` is the registry snapshot
    and `archived` the archive's validated `game_platforms` keyed by slug
    (`{}` for a v1/v2 archive, which has no list to create from).

    `action` is `"none"` (no platform), `"known"` (the slug is registered),
    `"create"` (registering it from the archive's entry is allowed) or
    `"refused"` (the record cannot land; `reason` says why). `plan_archive`
    and `apply_plan` both call it, so the preview and the import cannot
    disagree about which records a platform refuses.

    Read with `.get` (G87: absent is absent) and judged per record: a
    malformed value refuses only its own record, never the whole import.
    """
    value = item.get("platform")
    if value is None:
        return "none", None, None
    if not isinstance(value, str):
        return "refused", None, f"its game platform {value!r} is not a platform slug"
    slug = value.strip()
    if not slug:
        return "none", None, None
    if slug in known:
        return "known", slug, None
    if slug in archived:
        if may_create:
            return "create", slug, None
        return ("refused", slug,
                f"unknown game platform {slug!r} — a server admin must add "
                f"this platform")
    return "refused", slug, f"unknown game platform {slug!r}"


def _bad_location(item: dict) -> str | None:
    """Why the record's own `location` cannot be read as a name, or `None`.

    Checked for every record, in plan and apply alike, before anything is
    classified or written: a value that is not a string (or null) used to
    reach `.strip()` in plan only after the record's platform was listed for
    creation, and apply — finding no plan record for it — counted it as
    drift with no error. A copy's `location` is `_validated_copies`' job.
    """
    value = item.get("location")
    if value is None or isinstance(value, str):
        return None
    return f"its location {archive_reader._echo(repr(value))} is not a location name"


def _archive_visibility(item: dict) -> str | None:
    """The record's `visibility`, validated, or `None` when the key is
    absent or null (G87: a v1/v2 archive does not carry it, and that is not
    a claim that the item is visible).

    Only the values a write path accepts (`item_write.VISIBILITIES`) pass.
    `"public"` satisfies the column's CHECK but no write path sets it, so it
    refuses the record like any other value. Callers run this before the
    record's first write (G85); the `ValueError` lands in `apply_plan`'s
    per-item error list.
    """
    value = item.get("visibility")
    if value is None:
        return None
    if not isinstance(value, str) or value not in item_write.VISIBILITIES:
        # Capped: the value is untrusted and could be any size of JSON.
        shown = archive_reader._echo(value if isinstance(value, str) else repr(value))
        raise ValueError(
            i18n.gettext("Invalid visibility: %(value)r") % {"value": shown})
    return value


def _present(value) -> bool:
    """The CSV import's only-overwrite-with-a-nonempty-value discipline
    (csv_import.update_from_row), generalized to non-string columns:
    None and blank/whitespace-only strings don't count as "present"; 0,
    False, and other falsy-but-real values do."""
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def _location_chain(name: str, nodes: dict[str, dict]) -> list[str]:
    """`name` followed by its tree ancestors, nearest first. A name the tree
    does not list, or a legacy root, is a chain of one."""
    chain: list[str] = []
    while name is not None and name not in chain:
        chain.append(name)
        node = nodes.get(name)
        name = node["parent"] if node else None
    return chain


def _folded_nodes(nodes: dict[str, dict]) -> dict[str, list[str]]:
    """The tree's exact names grouped by `_location_fold` — how
    `find_by_path` (SQLite `NOCASE`) would match an item's reference."""
    folded: dict[str, list[str]] = {}
    for name in nodes:
        folded.setdefault(_location_fold(name), []).append(name)
    return folded


def _tree_name(name: str, nodes: dict[str, dict], folded: dict[str, list[str]]) -> str:
    """The tree node an item's `name` resolves to: the exact name when the
    tree lists it, else the one node it matches ASCII case-insensitively
    (an item naming `garage / bin 3` beside a tree node `Garage / Bin 3` —
    the same row to `find_by_path`). Ambiguous or unlisted: `name` itself,
    which the resolver makes a root, as before."""
    if name in nodes:
        return name
    matches = folded.get(_location_fold(name), [])
    return matches[0] if len(matches) == 1 else name


def _referenced_locations(library: dict, nodes: dict[str, dict]) -> set[str]:
    """Every location an archive item or copy names, with its tree ancestors.

    Read across *all* items, whatever their verdict will be: the set is what
    the top-level pass must leave alone, so that a node only a refused or
    skipped record uses is never written on that record's behalf (G85).
    Exact stripped names, the key the tree and the resolver use — and, for a
    name the tree does not list exactly, every node it matches by
    `_location_fold`, the way the resolver's `find_by_path` would match it.
    Leaving one of those out would seed it on a refused record's behalf."""
    folded = _folded_nodes(nodes)
    referenced: set[str] = set()
    for item in library.get("items") or []:
        if not isinstance(item, dict):
            continue
        names = [item.get("location")]
        copies = item.get("copies")
        if isinstance(copies, list):
            names.extend(c.get("location") for c in copies if isinstance(c, dict))
        for name in names:
            if not (isinstance(name, str) and name.strip()):
                continue
            name = name.strip()
            referenced.update(_location_chain(name, nodes))
            if name not in nodes:
                for match in folded.get(_location_fold(name), []):
                    referenced.update(_location_chain(match, nodes))
    return referenced


def _normalized_item(item: dict, title: str, isbn_pair, asin_val, media: str) -> dict:
    """The archive record as the write funnels will see it: cleaned
    identifiers, the canonical media type, and the defaults an absent key
    takes. Plan and apply both build it, so both judge the same values."""
    isbn_val, isbn10_val = isbn_pair or (None, None)
    item_norm = dict(item)
    item_norm["title"] = title
    item_norm["isbn"] = isbn_val
    # Always the cleaned pair's second element (None on a dropped or 979
    # ISBN) — never the archive's raw isbn10 verbatim, which could otherwise
    # disagree with the cleaned isbn and trip the funnel's own check digit
    # validation on isbn10 alone.
    item_norm["isbn10"] = isbn10_val
    item_norm["asin"] = asin_val
    item_norm["media_type"] = media
    item_norm["source"] = item.get("source") or "manual"
    # owned is NOT NULL DEFAULT 1 on the items table; 0 is a real value
    # (wishlist), so only fall back when it's truly absent.
    item_norm["owned"] = item.get("owned") if item.get("owned") is not None else 1
    # G87: an *absent* key means "this archive predates wishlist membership —
    # derive it from owned"; a *present* key belongs to the new boolean
    # contract and is handed through untouched for the write funnel to judge.
    # `bool(...)` here would destroy exactly that distinction: a present null,
    # "false" and [] would each become a silent True or False instead of a
    # reported item error. This file has already shipped that bug once, on
    # the `copies` key (issue #116).
    item_norm["wishlisted"] = (
        item["wishlisted"] if "wishlisted" in item else item_norm["owned"] == 0
    )
    return item_norm


def _archive_asin(item: dict) -> tuple:
    """`(raw, cleaned)` — the archive's ASIN and the value apply writes.
    A provider value (G72): a malformed one is dropped and reported, the row
    is still imported."""
    raw_asin = item.get("asin")
    if isinstance(raw_asin, str) and not raw_asin.strip(" \t"):
        raw_asin = None  # blank means absent, not malformed
    return raw_asin, isbn_svc.clean_asin(raw_asin)


#: Columns of `archive_format._ITEM_COLUMNS` an import never writes, from any
#: archive however old. `hardcover_user_book_id` is an id in one Hardcover
#: account's library (#285); the archive cannot say which account, so a
#: create stores none and an update keeps the recipient's own link.
_NOT_IMPORTED = frozenset({"hardcover_user_book_id"})


def _create_fields(db, item_norm: dict) -> dict:
    """The `insert_item` fields for a created record, all but `location_id`
    (resolved only once the record has passed its preflight)."""
    created_at = item_norm.get("created_at")
    if not _present(created_at):
        created_at = _sql_now(db)
    updated_at = item_norm.get("updated_at")
    if not _present(updated_at):
        updated_at = created_at
    fields = {col: item_norm.get(col) for col in archive_format._ITEM_COLUMNS
              if col not in _NOT_IMPORTED}
    # `cover_review_dismissed` is NOT NULL DEFAULT 0 (migration 32), but every
    # archive written before it lacks the key entirely and the comprehension
    # above turns an absent key into an explicit NULL — which insert_item
    # passes straight through to SQLite as a NOT NULL violation, failing the
    # whole import. Coerce to the column's own default instead of
    # special-casing the insert.
    fields["cover_review_dismissed"] = 1 if item_norm.get("cover_review_dismissed") else 0
    # Virtual field, not a column — the funnel routes it to list_items and
    # refuses an owned item on the wishlist before writing anything (G85).
    fields["wishlisted"] = item_norm["wishlisted"]
    fields["created_at"] = created_at
    fields["updated_at"] = updated_at
    return fields


def _update_fields(item_norm: dict) -> dict:
    """The `update_item_fields` values for a matched record, all but
    `location_id`, mirroring csv_import.update_from_row's
    only-overwrite-with-a-nonempty-value discipline (app/routers/items.py),
    extended to the archive's wider column set. created_at is never touched;
    updated_at always stamps to now (a bare touch when nothing else changed).
    """
    updates: dict[str, object] = {}
    for col in archive_format._ITEM_COLUMNS:
        if col in ("created_at", "updated_at") or col in _NOT_IMPORTED:
            continue
        val = item_norm.get(col)
        if isinstance(val, str):
            val = val.strip()
        if _present(val):
            updates[col] = val
    # G27: an overwrite, not an undo. `owned` is NOT NULL so `_present`
    # always admits it and it always overwrites; membership is the same
    # state by another name and follows it rather than being merged.
    updates["wishlisted"] = item_norm["wishlisted"]
    return updates


def _record_preflight(db, verdict: str, item_norm: dict, item_id=None, *, max_id: int) -> dict:
    """Every refusal a selected `create` or `update` can meet, raised before the
    record's first write — its platform registration and location get-or-create
    come after (G85). Writes nothing. `max_id` is the lookups' pre-import bound.

    `apply_plan` acts on the answer; `plan_archive` only asks whether it raises,
    to decide if the preview names the record's new platform and locations.
    One function, so the two cannot drift apart again.

    Returns what apply needs next, without `location_id`: for a create, `fields`,
    the validated `copies` and the `visibility`; for an update, `updates`.
    """
    if verdict == "create":
        copies = archive_reader._validated_copies(item_norm)
        rating_svc.validate(item_norm.get("rating"))
        visibility = _archive_visibility(item_norm)
        fields = _create_fields(db, item_norm)
        # The funnel's own checks — media type, reading status, owned, an owned
        # item on the wishlist, personal state's user. The platform is left to the
        # write: `_platform_decision` has judged it, and it may not be registered yet.
        item_write.preflight_write(db, fields, defer=("platform",))
        return {"fields": fields, "copies": copies, "visibility": visibility}

    updates = _update_fields(item_norm)
    # The collision-with-Trash check, while `updates` still holds every identifier
    # the record carries, so one a trashed row holds is refused, never dropped.
    item_write.refuse_trash_collision(db, "id = ?", [item_id], updates)
    rating_svc.validate(updates.get("rating"))
    # Visibility only ever tightens here, the `item_merge.merge_fill` rule:
    # an archive may make a matched item private, never make a private one
    # `household` again. An old archive restored after the user hid an item
    # would otherwise show it to the library's viewers (G27's one stated
    # exception to "the update path overwrites").
    if _archive_visibility(item_norm) == "private":
        updates["visibility"] = "private"
    item_write.preflight_write(db, updates, item_id=item_id, defer=("platform",))
    if item_norm["media_type"] == "dvd" or "disc_format" in updates:  # last, so a bad value is always refused
        row = db.execute("SELECT isbn, upc, disc_format FROM items_live WHERE id = ?",
                         (item_id,)).fetchone()
        same_title = db.execute(  # `_dedupe_lookup`'s title arm, Trash included
            "SELECT COUNT(*) FROM items WHERE (isbn IS NULL OR isbn = '') AND media_type = ? "
            "AND title = ? COLLATE NOCASE AND COALESCE(authors, '') = ? COLLATE NOCASE "
            "AND id <= ? AND household_id = (SELECT household_id FROM temp._scope)",
            (item_norm["media_type"], item_norm["title"], item_norm.get("authors") or "", max_id),
        ).fetchone()[0]
        for column in disc_format.withheld(row, item_norm, same_title):
            updates.pop(column, None)
    return {"updates": updates}


def _has_local_cover(item_id: int) -> bool:
    return (config.COVERS_DIR / f"{item_id}.jpg").is_file()


def _sql_now(db) -> str:
    return db.execute("SELECT datetime('now')").fetchone()[0]


# ---------------------------------------------------------------------------
# Import planner — pure classification of what an import would do.
# ---------------------------------------------------------------------------
#
# plan_archive() answers "what would importing this archive change?" without
# changing anything. It is the read half of the merge, split out so the UI can
# show a plan before the user commits to it (.devdocs/archive/completed/plan-import-preview-plan-apply.md).
# Purity is a hard, tested requirement: no inserts, no get-or-create, no cover
# writes — name resolution here is lookup-only.

_NAME_LOOKUP_TABLES = {
    "locations": "locations",
    "tags": "tags",
    "borrowers": "borrowers",
    "series": "series_meta",
}


def _existing_names(db, kind: str, fold=str.casefold) -> set[str]:
    """Casefolded set of the names already present in a name-keyed table
    (stripped only, with `fold=None`).

    The merge matches these NOCASE; comparing casefolded keys in Python is the
    read-only equivalent, and it costs one query per table instead of one per
    candidate name."""
    table = _NAME_LOOKUP_TABLES[kind]
    rows = db.execute(
        f"SELECT name FROM {table} WHERE household_id = {household.SCOPE_SQL}"
    ).fetchall()
    names = ((r["name"] or "").strip() for r in rows)
    return set(names) if fold is None else {fold(n) for n in names}


def borrower_names(name: str):
    """The names an imported borrower may resolve to, in order: `name`, then
    `name (2)`, `name (3)`, … (borrow requests, decision 6's suffix rule)."""
    yield name
    n = 2
    while True:
        yield f"{name} ({n})"
        n += 1


def borrower_key(name: str) -> str:
    """An imported borrower name as one archive name: stripped, ASCII letters
    folded, everything else as written — SQLite `NOCASE`, never `casefold()`
    (codex-B1, gemini-F3)."""
    return name.strip().translate(archive_reader._ASCII_FOLD)


def borrower_rows(db) -> list[dict]:
    """This household's borrowers as `resolve_borrower` reads them: id, name
    and account link, in id order."""
    return [dict(r) for r in db.execute(
        "SELECT id, name, user_id FROM borrowers_live ORDER BY id"
    )]


def resolve_borrower(name: str, rows: list[dict], taken) -> tuple[int | None, str | None]:
    """Where an imported borrower name lands: `(row id, None)` for an existing
    row, or `(None, candidate)` for a new row named `candidate`.

    **The one resolver** apply (`archive_apply._get_or_create_borrower`) and
    the preview (`plan_archive`'s borrower branch) both call, so they agree on
    every name (codex-B1). `name` is stripped. `rows` are the household's
    borrowers (`borrower_rows`, plus any row this run has made or, in the
    preview, would make), and `taken` the row ids other archive names already
    resolved to. Each candidate of `borrower_names` is compared as SQLite
    `NOCASE` compares it (ASCII letters folded only), and:

    - a row linked to no account, not taken, is matched (lowest id first);
    - a candidate any other row holds is skipped: an account-linked row (an
      import never lands a loan on a linked borrower, codex-R1), or a row
      another archive name took;
    - a candidate no row holds is created.
    """
    for candidate in borrower_names(name):
        folded = candidate.translate(archive_reader._ASCII_FOLD)
        held = [r for r in rows
                if (r["name"] or "").translate(archive_reader._ASCII_FOLD) == folded]
        free = [r["id"] for r in held if r["user_id"] is None and r["id"] not in taken]
        if free:
            return free[0], None
        if not held:
            return None, candidate
    raise AssertionError("unreachable")  # borrower_names never ends


def _location_fold(name: str) -> str:
    """A location name as `locations_svc.find_by_path` compares it: stripped,
    ASCII letters folded (SQLite `NOCASE`), everything else as written."""
    return name.strip().translate(archive_reader._ASCII_FOLD)


def _dedupe_lookup(db, *, title: str, isbn_val: str | None,
                   upc: str | None = None, media: str, authors, max_id: int):
    """The merge's dedupe lookup, plus the path that found it.

    Returns (row_or_None, basis) where basis is "isbn" for the exact path,
    "upc" for the barcode path and "title_authors" for the casefolded
    fallback. Every branch is bounded to rows that predate the import
    (id <= max_id) for the reason merge_archive documents — at plan time
    nothing has been inserted, so the bound covers every row and archive
    duplicates classify independently.

    The arms run in `_trashed_twin_lookup`'s order, with its guard: a record
    that carries an ISBN never reaches the title/author heuristic, so a valid
    unseen ISBN is a create even when an ISBN-less row shares its title (G81).
    `upc` is the archive's raw value, tested `is not None` as the funnel
    tests it. A live row holding it is a match: the insert funnel's UNIQUE
    key on (household, upc, media_type) would otherwise fail the record."""
    if isbn_val:
        row = db.execute(
            "SELECT id FROM items_live WHERE isbn = ? AND media_type = ? AND id <= ?",
            (isbn_val, media, max_id),
        ).fetchone()
        if row is not None:
            return row, "isbn"
    if upc is not None:
        row = db.execute(
            "SELECT id FROM items_live WHERE upc = ? AND media_type = ? AND id <= ?",
            (upc, media, max_id),
        ).fetchone()
        if row is not None:
            return row, "upc"
    if not isbn_val:
        row = db.execute(
            "SELECT id FROM items_live WHERE (isbn IS NULL OR isbn = '') "
            "AND media_type = ? AND title = ? COLLATE NOCASE "
            "AND COALESCE(authors, '') = ? COLLATE NOCASE AND id <= ?",
            (media, title, authors or "", max_id),
        ).fetchone()
        if row is not None:
            return row, "title_authors"
    return None, None


def _trashed_twin_lookup(db, *, title: str, isbn_val: str | None,
                         upc: str | None, media: str, authors, max_id: int):
    """The trashed row an archive record would bring back, plus the path that
    found it — `(row_or_None, basis)`, `row` carrying `id` and `cover_path`.

    Physical on purpose: it exists to find the row items_live hides. It runs
    only after `_dedupe_lookup` has found no live twin, so a live row always
    wins over a trashed one sharing its key.

    `_dedupe_lookup`'s three bases, the same `id <= max_id` bound, over the
    trashed rows. UPC is in both because the insert funnel's own collision rule
    keys on it: a live archive row whose UPC a trashed row holds is restored
    by `insert_item` whatever this says, so the plan must say `restore` for
    it or plan and apply disagree (G85). `upc` is the archive's raw value and
    is tested `is not None`, exactly as `item_write._trashed_twin` sees and
    tests it, for the same reason. The title/author base is the one the
    funnel cannot see at all — without it an ISBN-less row with a trashed
    twin was created as a second live row.
    """
    if isbn_val:
        row = db.execute(
            "SELECT id, cover_path FROM items WHERE isbn = ? AND media_type = ? "
            "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
            "ORDER BY id LIMIT 1",
            (isbn_val, media, max_id),
        ).fetchone()
        if row is not None:
            return row, "isbn"
    if upc is not None:
        row = db.execute(
            "SELECT id, cover_path FROM items WHERE upc = ? AND media_type = ? "
            "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
            "ORDER BY id LIMIT 1",
            (upc, media, max_id),
        ).fetchone()
        if row is not None:
            return row, "upc"
    if not isbn_val:
        row = db.execute(
            "SELECT id, cover_path FROM items WHERE (isbn IS NULL OR isbn = '') "
            "AND media_type = ? AND title = ? COLLATE NOCASE "
            "AND COALESCE(authors, '') = ? COLLATE NOCASE "
            "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
            "ORDER BY id LIMIT 1",
            (media, title, authors or "", max_id),
        ).fetchone()
        if row is not None:
            return row, "title_authors"
    return None, None

class _Verdict(NamedTuple):
    """One archive record's classification — see `_classify`."""
    verdict: str            # create / skip / update / restore
    basis: str | None       # the lookup path that found the twin
    twin: object            # the matched row (live or trashed), or None
    deleted: bool           # the incoming record is in its source's Trash
    twin_in_trash: bool     # the matched row is in local Trash


def _classify(db, item: dict, *, title: str, isbn_val: str | None,
              media: str, mode: str, max_id: int) -> _Verdict:
    """The import rule table, in one place. `plan_archive` and `apply_plan`
    both call it, so the drift check compares two answers the same code gave.

    | incoming | local twin | verdict |
    |---|---|---|
    | either  | live    | `skip` / `update` by mode — an import never trashes a live row |
    | live    | trashed | `restore` |
    | deleted | trashed | `skip` — left in Trash, its own deletion date kept |
    | either  | none    | `create` (a deleted one is created into Trash) |

    `deleted` is whether the record carries a non-null `deleted_at`. Read
    with `.get` on purpose (G87): an absent key is a v1 archive, and every
    one of its rows is live.
    """
    deleted = item.get("deleted_at") is not None
    authors = item.get("authors")
    row, basis = _dedupe_lookup(
        db, title=title, isbn_val=isbn_val, upc=item.get("upc"), media=media,
        authors=authors, max_id=max_id,
    )
    if row is not None:
        return _Verdict("update" if mode == "update" else "skip", basis, row,
                        deleted, False)
    twin, basis = _trashed_twin_lookup(
        db, title=title, isbn_val=isbn_val, upc=item.get("upc"), media=media,
        authors=authors, max_id=max_id,
    )
    if twin is not None:
        return _Verdict("skip" if deleted else "restore", basis, twin,
                        deleted, True)
    return _Verdict("create", None, None, deleted, False)


def _item_media_and_tags(item: dict) -> tuple[str, list[str]]:
    """The canonical media type and effective tag list for one archive item.

    One helper, called by both plan_archive and apply_plan, because the two
    must classify an item identically — the archive has no pydantic model
    for this, and two inline expressions drifted apart is exactly how a plan
    says "create" and an apply does something else.

    An item whose stored type names a retired alias becomes the canonical
    type *and* earns the Kids tag: an archive that says kids_book is making
    a statement about the book, the same statement the boot-time rewrite
    acted on. The tag list is deduped NOCASE because the create path inserts
    associations without OR IGNORE, so `kids` already present plus an
    appended `Kids` would raise on the primary key and leave a half-written
    record.
    """
    raw = (item.get("media_type") or "book").strip() or "book"
    media = config.canonical_media_type(raw)

    names: list[str] = []
    seen: set[str] = set()
    for name in item.get("tags") or []:
        name = (name or "").strip()
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        names.append(name)
    if media != raw and "kids" not in seen:
        names.append("Kids")
    return media, names


def _plain_text(value) -> str:
    """A stripped string, or "" for anything that is not text: a hand-built
    archive can hold a number or object where a name belongs, and the pre-scan
    runs outside every per-record guard. The per-record loop reports it."""
    return value.strip() if isinstance(value, str) else ""


def _identity_key(item: dict, media: str) -> tuple[str, str] | None:
    """The uniqueness slot this item would occupy, or None if it has none.

    Mirrors the two constraints the import can collide on:
    `UNIQUE(isbn, media_type)` and the partial unique on `(upc, media_type)`.
    Blank identifiers are not identities — one blank row per type is legal,
    and treating two of them as the same slot would be wrong in the other
    direction.
    """
    raw_isbn = _plain_text(item.get("isbn"))
    if raw_isbn:
        pair = isbn_svc.canonical_isbn_pair(raw_isbn)
        if pair:
            return ("isbn", f"{pair[0]}\x00{media}")
    raw_upc = _plain_text(item.get("upc"))
    if raw_upc:
        return ("upc", f"{raw_upc}\x00{media}")
    return None


def _aliased_collisions(library: dict) -> dict[int, str]:
    """Archive-local item ids that must be refused, mapped to the reason.

    An archive written by an older Shelf can hold `kids_book` X *and*
    `book` X. Canonicalised, both occupy one slot — and the dedupe lookup
    is deliberately bounded to rows that predate the import, so the second
    one is not seen as a duplicate of the first and its insert raises,
    after the location get-or-create has already written.

    So the aliased member of such a pair is refused up front, in plan and
    apply alike, before anything is written. The true `book` row imports
    untouched: the collision is an artefact of canonicalising, so the row
    that was canonicalised is the one that loses.
    """
    by_slot: dict[tuple[str, str], list[dict]] = {}
    for item in library.get("items") or []:
        if not isinstance(item, dict):
            continue
        raw = _plain_text(item.get("media_type")) or "book"
        media = config.canonical_media_type(raw)
        key = _identity_key(item, media)
        if key is None:
            continue
        by_slot.setdefault(key, []).append(item)

    refused: dict = {}
    for members in by_slot.values():
        if len(members) < 2:
            continue
        aliased = [
            m for m in members
            if config.canonical_media_type(
                _plain_text(m.get("media_type")) or "book"
            ) != (_plain_text(m.get("media_type")) or "book")
        ]
        if not aliased:
            continue  # a plain duplicate, not our doing — leave it alone
        keepers = [m for m in members if m not in aliased]
        kept_title = (keepers[0].get("title") if keepers else "") or "(untitled)"
        for m in aliased:
            ref = m.get("id")
            if ref is None:
                continue
            # Keyed by `_ref_key`, the same coercion the plan index uses, and
            # never by `int()`. An id is an int when Shelf wrote the archive
            # and "strings or nothing" in a hand-made one, so `int()` raises
            # on `"item-1"` — out here, outside the per-item `try`, which
            # takes down the whole plan rather than erroring one record. It
            # also folds `1.0` and `1` into one slot, so a refusal meant for
            # the aliased member would land on the keeper too.
            refused[_ref_key(ref)] = (
                f"{(m.get('title') or '(untitled)')!r} becomes the same book as "
                f"{kept_title!r} once its retired media type is canonicalised, "
                f"and both cannot occupy one identity — importing "
                f"{kept_title!r} only"
            )
    return refused


def plan_archive(db, reader: archive_reader.ArchiveReader, mode: str = "skip", *,
                 may_create_platforms: bool = False) -> dict:
    """Classify what merging this archive would do, writing nothing.

    Returns the plan contract:

        {"mode": …,
         "items": [{"ref", "title", "verdict", "basis", "cover"}, …],
         "summary": {…}}

    `verdict` is create/skip/update/restore — the rule table in `_classify`:
    `restore` is a live record whose twin is in local Trash, and a record
    that is in its source's Trash carries `"deleted": true` (a `create` for
    it lands in Trash; a `skip` leaves a trashed twin where it is).
    `basis` is the lookup path that produced a match (None for creates);
    `cover` is what apply would do to the target item's cover file —
    "install" when it will have none, "replace" when a matched item already
    has one (which apply only does under the replace_covers opt-in), "none"
    when no cover would be touched. Skipped items are "none": the merge does
    no cover work at all on a skip.

    Cover counts are an upper bound: entry presence is checked, but the bytes
    are not validated here (that is MAX_COVER_SIZE worth of reading per cover,
    and a cover that fails validation at apply time is simply not installed).

    Items that can never import (no title) are left out of `items` and
    reported in `summary["errors"]`, so the verdict counts always reconcile
    with the item records. So is a `create`/`update` on a game platform this
    instance does not have and may not add — `may_create_platforms` is the
    importer's server-admin status, and only a server admin's import may
    register a platform the archive lists. Its slug is in
    `summary["platforms_refused"]`; a slug the import would register is in
    `summary["platforms_create"]`, under the verdict that would register it.
    `summary["errors"]` is a sample of at most 20; `error_count` is the total.

    Each record carries `pos`, the item's index in the archive's `items`,
    which `apply_plan` pairs on.
    """
    if mode not in ("skip", "update"):
        mode = "skip"
    library = reader.library
    cover_names = reader.cover_names

    # Same bound as the merge's: everything currently in the table. Nothing is
    # inserted here, so this is just "match only pre-existing rows". The
    # physical table, not the view: a trashed row above the live maximum must
    # still be inside the bound, or the trashed-twin lookup cannot see it.
    max_id = db.execute("SELECT COALESCE(MAX(id), 0) AS m FROM items").fetchone()["m"]

    existing = {kind: _existing_names(db, kind) for kind in _NAME_LOOKUP_TABLES}
    # Locations match the way the resolver's `find_by_path` does: SQLite
    # `NOCASE`, which folds ASCII only, so `Straße` and `Strasse` stay two.
    existing["locations"] = {
        _location_fold(name) for name in _existing_names(db, "locations", fold=None)
    }
    pending: dict[str, dict[str, str]] = {kind: {} for kind in _NAME_LOOKUP_TABLES}
    # Borrowers resolve through apply's own resolver (`resolve_borrower`):
    # `borrower_rows` is the household's rows, to which each planned creation
    # is added under a provisional negative id, and `borrower_claims` maps each
    # archive name (`borrower_key`) to the row id it took, as apply's
    # `borrower_cache` does.
    borrower_rows_ = borrower_rows(db)
    borrower_claims: dict[str, int] = {}

    def note_borrower(name: str) -> None:
        key = borrower_key(name)
        if key in borrower_claims:
            return
        row_id, new_name = resolve_borrower(
            name, borrower_rows_, set(borrower_claims.values()))
        if row_id is None:
            row_id = -(len(pending["borrowers"]) + 1)
            borrower_rows_.append({"id": row_id, "name": new_name, "user_id": None})
            pending["borrowers"][new_name] = new_name
        borrower_claims[key] = row_id

    def note_name(kind: str, name) -> None:
        """Record a name the import would have to create, first-seen spelling
        wins. Lookup only — the get-or-create insert is apply's job."""
        if not isinstance(name, str):
            return  # a non-text name (e.g. a checkout's object borrower) is no name; apply reports the row
        name = name.strip()
        if not name:
            return
        if kind == "borrowers":
            note_borrower(name)
            return
        key = _location_fold(name) if kind == "locations" else name.casefold()
        if key in existing[kind] or key in pending[kind]:
            return
        pending[kind][key] = name

    tree_nodes = {entry["name"]: entry for entry in library["locations"]}
    tree_folded = _folded_nodes(tree_nodes)

    def note_location(name) -> None:
        """Note what resolving `name` would create, mirroring the resolver:
        the node's own path first, and its ancestors only when it is missing.
        Noted parents first, the order apply creates them."""
        # `.strip()` on a non-string raises into the record's error, as
        # apply's resolver does for the same record.
        current = (name or "").strip() or None
        if current is not None:
            current = _tree_name(current, tree_nodes, tree_folded)
        missing: list[str] = []
        while current is not None:
            key = _location_fold(current)
            if key in existing["locations"] or key in pending["locations"]:
                break
            missing.append(current)
            node = tree_nodes.get(current)
            current = node["parent"] if node and node["label"] is not None else None
        for path in reversed(missing):
            note_name("locations", path)

    def note_item_locations(item: dict, *, with_copies: bool) -> None:
        note_location(item.get("location"))
        copies = item.get("copies") if with_copies else None
        if isinstance(copies, list):
            for copy in copies:
                if isinstance(copy, dict):
                    note_location(copy.get("location"))

    # The merge seeds its get-or-create caches from the top-level lists before
    # touching items, so a tag/borrower that no item references still gets
    # created. Mirror that here or the would-create lists come up short.
    # Locations mirror apply's narrower rule: only nodes no item or copy
    # references are seeded up front; a referenced one is noted below, by
    # the records that would actually create it.
    referenced = _referenced_locations(library, tree_nodes)
    for loc in library["locations"]:
        if loc["name"] not in referenced:
            note_location(loc["name"])
    for tag in library.get("tags") or []:
        note_name("tags", (tag or {}).get("name") if isinstance(tag, dict) else None)
    for b in library.get("borrowers") or []:
        note_name("borrowers", (b or {}).get("name") if isinstance(b, dict) else None)
    for s in library.get("series") or []:
        note_name("series", (s or {}).get("name") if isinstance(s, dict) else None)

    # Refused before anything is classified, so plan and apply agree and
    # neither writes on behalf of a record that cannot land.
    refused_refs = _aliased_collisions(library)

    known_platforms = set(get_game_platforms(db))
    archived_platforms = {p["slug"]: p for p in library.get("game_platforms") or []}
    platforms_refused: set[str] = set()
    platforms_create: dict[str, set[str]] = {"create": set(), "update": set()}

    records: list[dict] = []
    errors: list[str] = []
    counts = {"create": 0, "skip": 0, "update": 0, "restore": 0}
    create_in_trash = 0
    # Live matches only — what "already in your library" rests on. A record
    # matched against a row in Trash is counted by its verdict, not here.
    by_basis = {"isbn": 0, "upc": 0, "title_authors": 0}
    covers_install = 0
    covers_replace = 0

    for pos, item in enumerate(library.get("items") or []):
        ref = item.get("id") if isinstance(item, dict) else None
        try:
            title = (item.get("title") or "").strip()
            if not title:
                errors.append(f"Archive item {ref}: missing title")
                continue
            # The same pre-clean apply_plan uses, so plan and apply dedupe on
            # the same value: a bad-ISBN row matches by title in both stages
            # rather than planning `create` and applying `update` (drift).
            if _ref_key(ref) in refused_refs:
                errors.append(f"Archive item {ref}: {refused_refs[_ref_key(ref)]}")
                continue
            bad_location = _bad_location(item)
            if bad_location:
                errors.append(f"Archive item {ref} ({title!r}): {bad_location}")
                continue
            raw_isbn = (item.get("isbn") or "").strip() or None
            isbn_pair = isbn_svc.canonical_isbn_pair(raw_isbn) if raw_isbn else None
            isbn_val = isbn_pair[0] if isbn_pair else None
            # No ASIN pre-clean here: _classify does not key on the ASIN, so
            # it cannot change a verdict. apply_plan cleans it (G72); a rule
            # that dedupes on the ASIN must clean it here too.
            media, item_tag_names = _item_media_and_tags(item)
            cover_arcname = item.get("cover")
            has_cover_entry = bool(cover_arcname) and cover_arcname in cover_names

            verdict, basis, row, deleted, twin_in_trash = _classify(
                db, item, title=title, isbn_val=isbn_val, media=media,
                mode=mode, max_id=max_id,
            )

            # Only the verdicts that write the incoming platform consult it:
            # a skip writes nothing, and a restore keeps the row's own fields.
            # Checked before any location is noted, since apply refuses the
            # record before it resolves one.
            passes = False
            if verdict in ("create", "update"):
                action, slug, reason = _platform_decision(
                    item, known_platforms, archived_platforms, may_create_platforms)
                if action == "refused":
                    if slug is not None:
                        platforms_refused.add(slug)
                    errors.append(f"Archive item {ref} ({title!r}): {reason}")
                    continue
                # Apply refuses a record that fails its preflight before it
                # registers a platform or resolves a location (G85), so the
                # preview names neither for it. The record keeps its verdict
                # here: apply reports it as an error.
                try:
                    _record_preflight(
                        db, verdict,
                        _normalized_item(item, title, isbn_pair,
                                         _archive_asin(item)[1], media),
                        row["id"] if verdict == "update" else None, max_id=max_id)
                    passes = True
                except Exception:
                    passes = False
                if action == "create" and passes:
                    platforms_create[verdict].add(slug)

            if verdict == "create":
                cover = "install" if has_cover_entry else "none"
                # Only an item that is actually created carries its
                # location/tag names in; a match reuses whatever is there.
                # Its copies' shelves too: `_import_copies` resolves them.
                if passes:
                    note_item_locations(item, with_copies=True)
                for tag_name in item_tag_names:
                    note_name("tags", tag_name)
                if deleted:
                    create_in_trash += 1
            elif verdict == "restore":
                # The restored row keeps its own fields and location, as a
                # restore through the insert funnel does; only the archive's
                # tags are attached, and its cover only fills a gap.
                cover = ("install" if has_cover_entry and not row["cover_path"]
                         else "none")
                for tag_name in item_tag_names:
                    note_name("tags", tag_name)
            elif verdict == "update":
                if not has_cover_entry:
                    cover = "none"
                elif _has_local_cover(row["id"]):
                    cover = "replace"
                else:
                    cover = "install"
                if passes:
                    note_item_locations(item, with_copies=False)
                for tag_name in item_tag_names:
                    note_name("tags", tag_name)
            else:
                cover = "none"

            counts[verdict] += 1
            if basis and not twin_in_trash:
                by_basis[basis] += 1
            if cover == "install":
                covers_install += 1
            elif cover == "replace":
                covers_replace += 1

            records.append({
                "ref": ref, "title": title, "verdict": verdict,
                "basis": basis, "cover": cover, "deleted": deleted,
                "pos": pos,
            })
        except Exception as e:
            errors.append(f"Archive item {ref}: {e}")

    created_refs = set()
    for rec in records:
        if rec["verdict"] != "create" or rec["ref"] is None:
            continue
        created_refs.add(_ref_key(rec["ref"]))

    # reads/checkouts attach to newly created items only (v1 contract), so
    # anything pointing at a match or an errored item lands nowhere. A
    # non-empty `reads` wins over a legacy `reading_log` (R7).
    reading_log = sum(
        1 for r in library.get("reads") or library.get("reading_log") or []
        if isinstance(r, dict) and _ref_key(r.get("item_id")) in created_refs
    )
    checkouts = sum(
        1 for r in library.get("checkouts") or []
        if isinstance(r, dict) and _ref_key(r.get("item_id")) in created_refs
    )
    for r in library.get("checkouts") or []:
        if isinstance(r, dict) and _ref_key(r.get("item_id")) in created_refs:
            note_name("borrowers", r.get("borrower"))

    vh_rows = library.get("valuation_history") or []
    vh_local = db.execute("SELECT COUNT(*) AS c FROM valuation_history_live").fetchone()["c"]

    return {
        "mode": mode,
        "items": records,
        "summary": {
            "items_total": len(records),
            "create": counts["create"],
            "skip": counts["skip"],
            "update": counts["update"],
            "restore": counts["restore"],
            "create_in_trash": create_in_trash,
            "by_basis": dict(by_basis),
            "covers_install": covers_install,
            "covers_replace": covers_replace,
            "would_create": {
                kind: list(pending[kind].values()) for kind in _NAME_LOOKUP_TABLES
            },
            "reading_log": reading_log,
            "checkouts": checkouts,
            "valuation_history": {"rows": len(vh_rows), "mergeable": vh_local == 0},
            "errors": errors[:20],
            "error_count": len(errors),
            "platforms_refused": sorted(platforms_refused),
            "platforms_create": {
                verdict: sorted(slugs) for verdict, slugs in platforms_create.items()
            },
        },
    }


def _ref_key(value):
    """Archive-local ids as they come out of JSON are ints (or, in a
    hand-made archive, strings or nothing). Anything else is coerced to a
    stable string so a malformed id can't blow up the plan index."""
    if isinstance(value, (int, str)) or value is None:
        return value
    return repr(value)
