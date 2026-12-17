# Physical copies

Use [Find this copy](user-guide/finding-a-copy.md) on the item page for read-only
context about one exact copy's recorded location and nearby Arrange order.

Shelf distinguishes the shared catalogue description from individual physical
objects through `item_copies`.

A catalogue item may have zero, one, or many copy rows. Copy-specific fields
include condition, acquisition details, provenance, notes, a local/accession
barcode, and physical location. Digital or service-backed availability is not
represented by an `item_copies` row merely because of its media type.

## Compatibility with `items.location_id`

The existing item-level location remains the compatibility field while the UI
is migrated incrementally. When an item write supplies a non-null
`location_id`, Shelf creates or updates one `is_primary = 1` copy. Clearing the
item location clears that primary copy's location but does not delete the
copy. Secondary copies are never moved by the legacy item field.

The upgrade backfill is deliberately conservative: only an item that is both
owned and already has an explicit legacy location receives a primary copy.
`owned` alone is not treated as proof that the item is physical.

The partial unique index on `item_copies(item_id)` permits at most one primary
copy, `(item_id, copy_number)` is unique, and `copy_barcode` is unique across
the whole server, across every library. Deleting an item permanently (a purge from Trash, or a merge's
husk) cascades to its copies; moving it to Trash hides them through the view
and writes nothing to them. Deleting a location
sets copy locations to `NULL`.

The copy table references the existing `locations` row rather than storing a
place of its own, so the location hierarchy that shipped alongside it in 0.36.0
(upstream issue #98) evolved without changing the catalogue/copy boundary at
all. A copy points at a location node; what that node is *inside* is the
location tree's business — see `app/services/locations.py`.

## The write funnel

`insert_copy` and `update_copy` in `app/services/item_copies.py` are the only
way a row reaches or changes in this table, and `purge_copy` /
`delete_copies_for_item` the only way one leaves it, guarded the same way
`app/services/item_write.py` is for `items`: column names are validated against `PRAGMA table_info`, so an
unknown column raises rather than being silently dropped, and unset columns take
their schema defaults. A location change clears the copy's location-scoped
`position_order` — a shelf position means nothing on a different shelf — unless
the caller passes one explicitly, which is how Shelf Fill's append and Arrange's
renumber keep working. Two set-based backfills stay raw and are allowlisted by
path in `tests/test_item_write.py`.

`add_copy` is the funnel's front door for the item page: it numbers the new
copy above the item's current highest and decides `is_primary` from what the
item already has, so no caller reproduces either rule. A copy added to an item
that has none becomes the primary, and `items.location_id` is re-pointed at it
so the seam and the primary still mirror each other.

## Removing a copy, and the promotion

**Remove copy** on the item page calls `trash_copy`, which moves one copy to
Trash and then keeps every reader of "where is this item?" answering alike:

- Removing a **secondary** changes nothing else. The seam and the primary copy
  are untouched.
- Removing the **primary** while others survive promotes the
  **lowest-numbered survivor** (`ORDER BY copy_number, id`) to
  `is_primary = 1` and re-points `items.location_id` at *that copy's*
  location, so Browse, CSV export, the archive and Scan keep reading a real
  location rather than a new null. The promotion is silent — nothing is
  announced to the user.
- Removing the **last** copy sets `items.location_id` to NULL and leaves the
  item row standing. A located item with no copies is a legitimate state.

The survivor is marked primary *before* the seam is written, because the seam
write re-enters `sync_primary_location`, which creates a primary when it finds
none — a seam write made while the item has no primary would invent a copy
rather than move one.

Removal is reversible. The copy keeps its row, with its condition, acquisition
details and provenance, and gets a `deleted_at` stamp; every read of copies
goes through the `copies_live` view, which hides a copy whose own column is set
and every copy of an item whose column is set. The **Trash** page lists it
under its item, and **Restore** (`restore_copy`) brings it back. Only two
things still `DELETE` a copy row: an owner's **Delete permanently** on the
Trash page (`purge_copy`, which accepts only a trashed copy), and the archive
import removing the placeholder primary it just created
(`delete_copies_for_item`). A purge needs no promotion: the copy was demoted
and the survivors settled when it was trashed.

Trashing a copy **demotes it in the same statement that stamps it**. The
partial index that allows one primary per item spans trashed rows, so without
the demote, trashing an item's only primary copy and then adding another would
collide with the trashed row still holding the slot. A restored copy comes back
as a secondary, or as the primary when the item has none.

## Copy barcodes

`copy_barcode` is free text and `UNIQUE` across every copy, trashed or live. Two
kinds share the column:

- **Generated codes** (`app/services/copy_labels.py`, Collector tools) follow
  `PREFIX-NNNNNN` — the prefix is the `copy_barcode_prefix` setting (`SHF` by
  default, 1–8 alphanumerics), the number one past the highest any copy has held
  under it, read from the physical table because a trashed copy still holds its
  slot. Bulk assignment writes a whole scope in one `BEGIN IMMEDIATE`.
- **Hand-typed codes** stay exactly as typed. They follow no format, never
  advance the generated counter, and never fall inside a printed code range.

## Which surfaces write copies

The **item page** is a writer as well as a reader: a copy can be
added, edited in place and removed there, through five `editor` routes in
`app/routers/item_copies.py`. Before it, the only way a second copy came into
being was merging two items, which is a side effect rather than a way to say
"I own two of these" — so the condition, acquisition and provenance columns,
and the per-copy barcode Shelf Fill scans, had no producer at all.

## Which surfaces read copies

Since 0.38.0 (upstream issue #116) these read `item_copies` directly:

- the item page, which lists every copy with its location and shelf position;
- the [audit report](user-guide/audits.md) (`app/services/audits.py`), which
  expects a copy on the shelf it is filed at, primary or not, falls back to the
  item's location only for an item with no copy record, and shows a count when
  two copies of one item share a shelf and an ISBN confirmed them;
- Scan's **Inventory** mode, which confirms on any copy at the audited shelf
  and, when an item has two or more copies and none is here, reports where they
  are instead of moving one;
- Scan's **Lookup** mode, which names every distinct copy location;
- every existing-item Scan mode, through `app/services/barcode_resolve.py`: a
  scanned **copy barcode** resolves to its copy before any ISBN or UPC read,
  and Inventory and Move then relocate that one copy (`item_copies.relocate_copy`
  — the primary through the item funnel so the seam follows, any other copy
  alone), while Lend, Return and Quick Rate act on its item;
- the portable archive, which carries a `copies` array per item.

**Browse** reads the copies too: its Location filter matches an item when the
seam *or any live copy* names the location (`browse_filters.LOCATED_AT_SQL`),
the count beside each location counts an item once per place it sits (so the
counts may sum past the total), "No location" means no place at all, and the
list view's Location column names every place (`location_names`). With
**Include sublocations** on, the filter and the counts take in every place
below (`browse_filters.LOCATED_BELOW_SQL`). An item is still one row — a copy
is not a second grid entry.

These still read the `items.location_id` seam: Scan's **Move** mode,
the **valuation report** (`app/routers/valuation.py`) and the Stats dashboard's
**By Location** panel (`app/routers/pages.py`). Move is a deliberate
exemption with its own planned work. The last two are a decision rather than
an oversight: emitting one row per physical copy would change the totals of an
insurance report, and that question — is a second copy valued separately, or is
value per title? — deserves answering on its own rather than as a side effect.

Where an item has no copy rows at all, every copy-reading surface falls back to
the seam. That is a real state, not only a legacy one: the backfill above is
deliberately conservative, so a wishlist item with a location has no copy row.

**Copies are not reconciled onto a matched item on re-import.** An archive
restores copies for items it creates; an item that already exists locally keeps
its own copies untouched, because merging two copy sets by `copy_number` is a
guess and would duplicate on every repeat import. Revisit if a user asks for
copies to sync on re-import.
