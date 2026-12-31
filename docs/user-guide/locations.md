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

It is also cleared as the default of any series that used it. The question before the location is
deleted names that series, or says how many there are.

## Set a location for a whole series

A series can have a default location. A book that joins the series and has no
location gets it, and so does a book of the series on your wishlist when you buy it. See
[Series → Default location](series.md#default-location-for-a-series).

## Finding what else is here

A location shown on an item page is a link to Browse, filtered to that
location. It opens **that one location, not the places inside it**: clicking a
shelf shows what is on that shelf, and clicking a room shows only the items
filed on the room itself.

To see what is on the shelves in the room too, tick **Include sublocations**
beside Browse's Location filter. It follows the tree, not the names, so Garage
never matches Garage 2. A bin you move under another parent takes its contents
along, and a copy you already moved out of the bin stays where you put it.

## The page of a location

Every location has its own page. To open it, click the location's name:

- in **Settings → Library → Locations**;
- at the top of its **Arrange** page;
- beside **Location** on a copy's [Find this copy](finding-a-copy.md) page.

You can also scan its [printed label](#print-a-label-for-a-location).

The page shows where the location sits, with a link to each place above it.
**Here** counts the items and copies filed on the location itself. When there
are places inside it, **Here and below** counts those too. Each line opens
Browse with the same items. **Inside this location** lists the places directly
inside it, each with the number of items there and below.

The page lists no titles. Use Browse for those. What you can do from the page
depends on your role in the library:

| Action | Who | What it does |
|---|---|---|
| **Browse** | everyone | Shows what is filed on this location |
| **Arrange** | everyone; only members and owners can save | Opens the [shelf order](#arrange-a-physical-shelf) |
| **Shelf Fill** | members and owners, while the Shelf Fill feature is on | Opens [Shelf Fill](shelf-fill.md) with this location chosen |
| **Audit** | members and owners | Opens Scan in Inventory mode with this location chosen. The [audit](audits.md) starts when you press **Start audit** |
| **Print label** | members and owners | Opens the label sheet for this location |
| **Print labels for everything below** | members and owners, when there are places inside | Opens the sheet for this location and every place under it |
| **Edit in Settings** | owners | Opens Settings, where you rename, move or delete it |

## Print a label for a location

A location label has a QR code. Put it on a box or a shelf, then scan it with a
phone's camera to open the page of that location. The label also shows the
location's own name and, unless it is a top-level location, its full path. Long
text is cut to fit.

Location labels need no optional feature. [Copy labels](labels.md) are
separate: they carry a barcode for one copy of an item.

1. A server admin saves the **Public address** in Settings → Library. This is
   the address other devices use to open Shelf. Nothing prints without it. See
   [Settings → Public address](settings.md#public-address).
2. Open the location's page and choose **Print label**, or **Print labels for
   everything below** for the location and every place under it.
3. Check the address shown above the labels. A printed label cannot be
   changed. If the address works only on the computer Shelf runs on, the page
   says so.
4. Choose the label stock and the first free position, press **Update sheet**,
   then **Print**.

The sheets, the limit of 300 labels on one page and the printer settings are
the same as for copy labels. See [Printing labels](labels.md#printing-labels).
Print one label first and scan it with your phone.
While you print a run of several pages, do not rename, move or reorder the
places in it. The next page would then repeat a label or miss one.

### What a label does when things change

- **You rename or move the location.** The code still opens it. The printed
  name and path are now old, so print a new label if you want them right.
- **You delete the location.** The code stops working. Shelf does not give its
  number to another location in the same database.
- **The address of Shelf changes.** The code opens the old address. Save the
  new **Public address** and print the labels again.
- **You restore an older backup.** Locations keep the numbers they had in that
  backup. A location made after the backup is gone, and a new location can get
  its number. Scan your labels again to check them.
- **You move to another Shelf with a
  [portable archive](import-and-export.md#portable-archive).** The archive does
  not carry the numbers. Every location the import creates gets a new one, so
  an old label can open another place or none. Print the labels again after the
  move.

### Who can open a label

A label gives no access. Someone who is not signed in sees the sign-in page
first, and the location opens after they sign in. They then see what their role
allows.

A label opens only in the library you are looking at. If it belongs to another
of your libraries, Shelf says **Location not found**. Switch to that library
and scan it again. A deleted location gives the same message.

## Compatibility

Shelf continues to keep an unambiguous full path in the existing `locations.name` field. This lets older catalogue, browse and export code display `Living Room / Shelf 1` without needing to understand the hierarchy immediately, while the new `label` and `parent_id` fields hold the real tree structure.

The [portable archive](import-and-export.md#portable-archive) carries the tree, so nested locations arrive nested on the receiving server. An archive from an older Shelf carries only full paths, and each one arrives as a top-level location. Locations an import creates get new numbers, so [labels you printed before](#what-a-label-does-when-things-change) must be printed again.

## Arrange a physical shelf

Positions are assigned as you scan in [Shelf Fill](shelf-fill.md); this page is
where you change them afterwards.

Each location can have an explicit order for the physical copies stored directly
there. Choose **Arrange** on the [location's page](#the-page-of-a-location), or
beside its name in **Settings → Library → Locations**. Members and owners can
put the copies in their real left-to-right (or top-to-bottom) order. Viewers
can look at the order but not change it.

To move a copy, drag it, or press **Move up** or **Move down** on its row. The
buttons work by keyboard and by touch, and each press moves the copy one place.

Your moves are not kept until you press **Save order**. The button stands above
and below the list; both do the same, and the message shows beside both. If you
reload the page before you save, your moves are lost. If you change the order
while a save or an automatic sort is still running, the page says that an
earlier order was saved. Press **Save order** again to keep the order you now
see.

When a save fails, the message says what to do:

- *No reply from Shelf, so this may not have been saved. Check your connection
  and try again.* Your order stays on the page. Press **Save order** again.
- *You are signed out, so nothing was saved. Sign in in another tab, then try
  again here.* Your order stays on the page here too. Do not reload it: sign in
  in another tab, then press **Save order** again.
- *A copy was added here or taken away since you opened this page, so nothing was
  saved. Reload the page and set the order again.* The page does not show the
  copies that are here now, so this order cannot be saved. The reload drops your
  moves.

The **#** number beside a copy is its saved position, so it does not change
until the new order is saved. A copy that has never had a position shows no
number.

Shelf can also auto-order that location by title, creator, series position,
release date/year or periodical issue. Series position uses the same natural
order as the Series page: 3.9 before 3.10, 44 before 44a. When optional Periodicals or Music
metadata is installed, the richer issue/release dates are used automatically;
otherwise the core catalogue fields provide the fallback order.

An automatic sort is saved as soon as you press it. It replaces any moves you
have not saved.

Ordering is copy-specific, so two copies of the same title can sit next to each
other and retain distinct positions.

