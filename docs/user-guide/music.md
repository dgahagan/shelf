# Music

Shelf can catalogue exact music releases rather than treating a title as one undifferentiated record.

![A CD in Shelf, with its label, location and cover](../../screenshots/detail-music.png)

Supported music formats are **Vinyl**, **Cassette**, **CD** and **Digital Music**. CD reuses Shelf's existing CD media type. There is deliberately no catch-all "other" format: when MusicBrainz reports a medium Shelf does not recognise, the add screen asks you to choose the format rather than guessing.

**Your music** shows up to 250 releases per page, with **Previous** and **Next** to move between pages. The search above the list looks on MusicBrainz, not in your collection.

## Add a release

Open **Explore → Music** from the navigation bar. Search MusicBrainz by any combination of:

- release title;
- artist;
- UPC/EAN barcode;
- catalogue number.

A barcode without a single digit is not searched: Shelf says so and keeps what you typed.

Shelf searches MusicBrainz **releases**, not only release groups, so different pressings can retain their own country, date, label, catalogue number, packaging and medium format.

Choose the matching result, confirm the Shelf format and optional physical location, then add it. If Shelf refuses to add it, the Music page shows the reason and adds nothing; your browser's **Back** returns to your search and runs it again.

If you already have the release, Shelf opens that item instead of adding a second one:

- **On your wishlist:** it becomes owned, comes off the wishlist and goes on the location you chose. With no location chosen, it keeps the one saved with the wish.
- **In Trash:** it is restored. If you did not own it, it also becomes owned, on the location you chose.
- **Already owned:** nothing changes.

The item's page shows **Owned** beside the format when you own it.

MusicBrainz sometimes merges two entries for the same release into one. If you add the old entry and already have the one that replaced it, Shelf opens the item you have.

You can also scan the barcode on the **Scan** tab. Shelf looks the barcode up on MusicBrainz and files the exact release. When several pressings share the barcode, the scan card asks you to choose one. Scanning works with the Music feature turned off. See [Scanning → Media types](scanning.md#media-types).

## Track lists and multi-disc releases

The Music detail page keeps the MusicBrainz medium hierarchy. Multi-disc releases remain separated by medium and vinyl-style track positions such as `A1`, `A2`, `B1` are stored as text instead of being forced into simple integers.

Each track can retain its MusicBrainz recording identity, artist credit and duration.

## Artwork

After adding an exact release, Shelf asks Cover Art Archive for artwork associated with that MusicBrainz release. A front image is preferred. Existing Shelf cover artwork is never overwritten by a refresh.

To choose a different image, use **Find cover** on the item page. It shows the front, back, disc and other images the Cover Art Archive holds for the exact release saved on the item. Pick one to replace the cover. It never searches by title, so an item with no saved release, or a release with no artwork, says so; you can still paste an image URL or upload a file. To save a release on an item you entered by hand, match it first (see below). A box set can have dozens of images, and they load about one a second, so a pick made while they load can take several seconds.

Music artwork is shown square and uncropped wherever Shelf shows a cover: Browse, Home, share pages, the list view and other thumbnails, the cover review queue, the cover picker, scan cards, and the Music item page, which shows the cover in its header. Books, games and films keep their taller portrait box. In a Browse grid showing all types, a record sits beside taller book covers, so a row can be uneven; pick a music type in the **Type** filter and the grid is uniform.

The creator field is labelled **Artist** for music when you add or edit a release, in Photo Intake, and in Browse's list view when a music type is picked in the **Type** filter.

## Alternate formats

MusicBrainz Release Group identity is stored separately from the exact release identity. If two catalogued releases share a Release Group, Shelf links them using its existing `format` item relationship while preserving each exact release as its own catalogue item.

## Match an existing item to a release

A music item you entered by hand, or one with no MusicBrainz release, can be matched to an exact release. Anyone who can edit the item opens it and uses **Match MusicBrainz release**. Search by title, artist, barcode or catalogue number, then open one pressing to review it: its label, catalogue number, date, country, format and full track list.

The review lists each catalogue field MusicBrainz would change: title, artist, label and year. Tick only the ones you want replaced, or use **Tick all boxes**. **Save** attaches the release and its track list, changes only the ticked fields, and fetches a cover if the item has none. Cancel changes nothing. The item keeps its copies, locations, notes, lists, cover artwork and Discogs choice.

A release can be matched only when MusicBrainz has its complete track list. If a disc on the release has no tracks entered, Shelf says so and does not match it. A release that another item already holds cannot be matched a second time.

A refused match leaves you on the release's page, with the reason above the release, and changes nothing.

## Refresh metadata

Members and owners can refresh an exact release from its Music page. Provider-owned release and track metadata is replaced from MusicBrainz while Shelf's catalogue identity remains the same. Refresh never changes the item's own title, artist, label or year, so a field you kept when you matched the item stays as you left it.

If MusicBrainz has merged the release into another one, the item takes the release that replaced it. When another item already holds that release, the refresh is refused with *This release is already in a library or in Trash*, and nothing changes.

A refused refresh leaves you on the release's page, with the reason above the release, and changes nothing. MusicBrainz may be busy or out of reach, or it may no longer have the release.

A release belongs to a music item. If you change a CD to a book, and then add the same release again, Shelf files it as a new item and leaves the book as it is.

## Physical copies

Release metadata does not store condition, acquisition details or provenance. Those belong to Shelf's physical-copy model, so two physical copies of the same pressing can eventually share one music release record while keeping their own copy-specific state.

## Discogs

Discogs is optional exact-pressing enrichment for a Music item. Add a personal access token under **Settings → Integrations → Discogs**, then open a Music item and use the Discogs panel to search concrete releases by title, artist, barcode or catalogue number.

Choosing **Use this pressing** validates the concrete Discogs Release and remembers only that Release ID in Shelf. MusicBrainz remains the canonical release identity, and choosing or clearing a Discogs pressing does not replace the MusicBrainz release. If Shelf refuses the choice, the reason shows on the release's page and nothing changes.

Shelf does not permanently copy the Discogs API response into its release metadata. The panel can load fresh Discogs details on demand and links back to the selected release with attribution. Discogs artwork is not imported, and condition, acquisition details and provenance continue to belong to Shelf's physical-copy records rather than to the Discogs selection.
