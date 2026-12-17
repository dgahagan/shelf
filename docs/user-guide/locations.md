# Locations

Shelf can organise physical media in nested locations instead of forcing every place into one flat list.

A location may be as broad or as specific as you need. For example:

- `Living Room`
- `Living Room / Bookcase`
- `Living Room / Bookcase / Shelf 1`
- `Bedroom / Shelf 1`

The same label can therefore appear beneath different parents: `Shelf 1` in the living room is a different place from `Shelf 1` in the bedroom.

## Create a nested location

Open **Settings → Library → Locations**. Enter the new location label and, if it belongs inside another location, choose it as the parent. Leave the parent at **Top level** to create a top-level location.

There is no fixed room/bookcase/shelf structure. Any level can be omitted and nesting can be as deep as your collection needs.

## Move or rename a location

Existing locations can be renamed or moved beneath another parent from the same Settings card. Shelf rewrites the displayed full path for that location and all of its descendants in one transaction, so existing item assignments continue to point at the same location records.

The **Parent** list on a location's edit form offers only the places it can go inside: the location itself and everything nested beneath it are left out, because a location cannot be moved inside its own contents. Shelf still refuses such a move if one is submitted some other way.

## Delete a location

A location that still contains child locations cannot be deleted. Move or delete the children first.

Deleting a leaf location clears that location from items that used it. When the physical-copy model is present, the copy itself is retained and only its location is cleared.

## Finding what else is here

A location shown on an item page is a link to Browse, filtered to that
location. It opens **that one location, not the places inside it**: clicking a
shelf shows what is on that shelf, and clicking a room shows only the items
filed on the room itself.

To see what is on the shelves in the room too, tick **Include sublocations**
beside Browse's Location filter. It follows the tree, not the names, so Garage
never matches Garage 2. A bin you move under another parent takes its contents
along, and a copy you already moved out of the bin stays where you put it.

## Compatibility

Shelf continues to keep an unambiguous full path in the existing `locations.name` field. This lets older catalogue, browse and export code display `Living Room / Shelf 1` without needing to understand the hierarchy immediately, while the new `label` and `parent_id` fields hold the real tree structure.

The [portable archive](import-and-export.md#portable-archive) carries the tree, so nested locations arrive nested on the receiving server. An archive from an older Shelf carries only full paths, and each one arrives as a top-level location.

## Arrange a physical shelf

Positions are assigned as you scan in [Shelf Fill](shelf-fill.md); this page is
where you change them afterwards.

Each location can have an explicit order for the physical copies stored directly
there. In **Settings → Library → Locations**, choose **Arrange** beside a room,
bookcase or shelf. Members and owners can drag copies into their real left-to-right (or
top-to-bottom) order and save it.

Shelf can also auto-order that location by title, creator, series position,
release date/year or periodical issue. Series position uses the same natural
order as the Series page: 3.9 before 3.10, 44 before 44a. When optional Periodicals or Music
metadata is installed, the richer issue/release dates are used automatically;
otherwise the core catalogue fields provide the fallback order.

Ordering is copy-specific, so two copies of the same title can sit next to each
other and retain distinct positions.

