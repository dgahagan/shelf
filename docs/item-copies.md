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
`location_id`, the primary copy moves there, whether or not the item is owned.
If the item has no primary copy, **only an owned item gets one**. On an unowned
item the location is a note about a wished-for thing, not evidence of an object,
so it stays in `items.location_id` alone. Clearing the
item location clears that primary copy's location but does not delete the
copy. Secondary copies are never moved by the legacy item field.

**An item that becomes owned gets its first copy then.** When a write through
`update_item_fields` or `update_items_fields` turns an unowned item owned, and
the item has a location and no live copy, the funnel creates the primary copy
there. Only the change counts: writing `owned = 1` over an owned item with no
copies creates none.

**A wish that kept two copies may be bought at the shelf of the second.** The same
change, with a location where another live copy stands that is not missing, makes that copy
the primary one (`lead_with_copy_at`). The first copy stays where it is. Without this the
write would move the first copy onto a shelf that holds the second. Shelf Fill does the same
when it files a bought item on the shelf of its session.

Two callers do not follow the plain rule:

- **The edit form** posts the location back on every save. It drops an
  unchanged location when that location is blank, so a save cannot clear a
  primary copy's own location. It also drops one when the item has no live copy,
  so a save cannot create a copy nobody asked for.
- **A duplicate merge** marks the kept item owned with `mark_owned_without_copy`
  when only the merged-away one was. The kept item's shelf was for a wished-for
  thing, so it does not become a copy. `set_location_without_copy` is the
  matching write for a location taken from the merged-away item. In a merge of
  three or more records, the next pair finds the kept item owned and located,
  and gives it a first copy if it still has none.

An owned record with no copy and no location may be a second object or the same one
entered twice. The Duplicates page asks, and only a ticked **I own both of these**
(`own_each` in `POST /api/items/merge`) gives each owned record a copy first, with
`add_copy`. An eBook or an item from a digital server gets none.

A merge otherwise follows the same mirror rule: once the copies have moved, the
kept item's location is set to its primary copy's.

The upgrade backfill is deliberately conservative: only an item that is both
owned and already has an explicit legacy location receives a primary copy.
`owned` alone is not treated as proof that the item is physical.

The partial unique index on `item_copies(item_id)` permits at most one primary
copy, `(item_id, copy_number)` is unique, and `copy_barcode` is unique across
the whole server, across every library. Deleting an item permanently (a purge from Trash) cascades
to its copies, those that have left included; a merge moves the merged-away
item's copies to the kept item before it deletes the row. Moving an item to Trash
hides them through the view and writes nothing to them. Deleting a location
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
that has none becomes the primary, whether or not the item is owned, and
`items.location_id` is re-pointed at it so the seam and the primary still
mirror each other.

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
write re-enters `sync_primary_location`, which creates a primary for an owned
item when it finds none — a seam write made while the item has no primary would
invent a copy rather than move one.

Removal is reversible. The copy keeps its row, with its condition, acquisition
details and provenance, and gets a `deleted_at` stamp; every read of copies
goes through the `copies_live` view, which hides a copy whose own column is set,
every copy of an item whose column is set, and every copy that has left (the
next section). The **Trash** page lists it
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

## When a copy leaves

Trash is for a record made by mistake. A copy that was real and is gone keeps
its row, and three nullable columns say what happened (migrations 136–138):

- `left_on` — the day, `YYYY-MM-DD`. NULL means the copy is still here.
- `left_reason` — `donated`, `sold`, `gifted`, `replaced` or `lost`.
- `left_note` — free text of at most 500 characters, or NULL. It may name a
  person, so only a member or owner is shown it.

`copies_live` hides a copy whose `left_on` is set, so every reader of that view
stops counting it. No purge from the Trash page selects it on its own, because
its `deleted_at` is NULL. It goes only when its item is deleted permanently.

**Three functions in `app/services/item_copies.py` write these columns**, and
both row-level funnels refuse the names:

- `depart_copy` stamps a live copy. The same statement demotes it, for the
  reason `trash_copy` does, ends its missing mark and clears its
  `position_order`. Then it settles the item exactly as Remove copy does: a
  survivor is promoted, or the last copy's going clears `items.location_id`.
- `edit_departure` corrects the day, reason and note of a copy that has left.
- `return_copy` clears the three columns. The copy comes back under a restored
  copy's primary rule. If the item was not owned it becomes owned, and the item
  funnel then takes it off the wishlist.

**A departed copy keeps** its number, its barcode, its condition, acquisition
details, provenance and notes, and its `location_id`, which is the shelf it goes
back to. The number and the barcode stay taken, so no other copy can get either.

**The rules a person meets are in `app/services/copy_departures.py`**, called by
`app/routers/copy_departures.py`. Two apply only when the item's last live copy
leaves: an open loan refuses it, because a loan names an item and not a copy,
and an owned item needs an answer about ownership. An owned item that never had
a copy row can be recorded too: the copy is created at the item's location and
leaves in the same transaction. That is not offered for an ebook, for an item
with an `abs_id`, or once a copy of the item has left. A copy that has left
cannot be trashed; it is put back first.

`departed_for_item` and `departed_copy` read these rows from the physical table,
joined to `items_live`, so the household, private-item and Trash rules still
apply.

## Copy barcodes

`copy_barcode` is free text and `UNIQUE` across every copy: live, trashed or
departed. Two
kinds share the column:

- **Generated codes** (`app/services/copy_labels.py`, Collector tools) follow
  `PREFIX-NNNNNN` — the prefix is the `copy_barcode_prefix` setting (`SHF` by
  default, 1–8 alphanumerics), the number one past the highest any copy has held
  under it, read from the physical table because a trashed or departed copy still
  holds its slot. Bulk assignment writes a whole scope in one `BEGIN IMMEDIATE`.
- **Hand-typed codes** stay exactly as typed. They follow no format, never
  advance the generated counter, and never fall inside a printed code range.

## Which surfaces write copies

The **item page** is a writer as well as a reader: a copy can be
added, edited in place and removed there, through the `editor` routes in
`app/routers/item_copies.py`, and recorded as gone, corrected or put back
through those in `app/routers/copy_departures.py`. Before the first of these,
the only way a second copy came into being was merging two items, which is a
side effect rather than a way to say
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
  alone), while Lend, Return and Quick Rate act on its item. The label of a
  copy that has left is reported in every mode and acted on in none;
- the portable archive, which carries a `copies` array per item, trashed and
  departed copies included.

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

Where an item has no live copy, every copy-reading surface falls back to the
seam, which is NULL once a last copy was removed or left. An item with a
location and no copy row is a real state, not only a legacy one: an unowned item
given a location has no copy row, whether it came from an upgrade or was added
today.

**Copies are not reconciled onto a matched item on re-import.** An archive
restores copies for items it creates; an item that already exists locally keeps
its own copies untouched, because merging two copy sets by `copy_number` is a
guess and would duplicate on every repeat import. Revisit if a user asks for
copies to sync on re-import.

**A departure in an archive** is checked before the item's first write
(`archive_reader._valid_departure`), by the form's own parsers. A bad reason,
date or note, a reason or note with no date, or a copy that is also in Trash
refuses the whole item. A date later than this server's today is accepted,
because the source server may be in another time zone. The import writes the copy
live, then replays the departure through `depart_copy`, without asking about
loans or ownership: it records a past fact.
