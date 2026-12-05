# Music

Shelf can catalogue exact music releases rather than treating a title as one undifferentiated record.

Supported music formats are **Vinyl**, **Cassette**, **CD** and **Digital Music**. CD reuses Shelf's existing CD media type. There is deliberately no catch-all "other" format: when MusicBrainz reports a medium Shelf does not recognise, the add screen asks you to choose the format rather than guessing.

## Add a release

Open **Explore → Music** from the navigation bar. Search MusicBrainz by any combination of:

- release title;
- artist;
- UPC/EAN barcode;
- catalogue number.

Shelf searches MusicBrainz **releases**, not only release groups, so different pressings can retain their own country, date, label, catalogue number, packaging and medium format.

Choose the matching result, confirm the Shelf format and optional physical location, then add it.

You can also scan the barcode on the **Scan** tab. Shelf looks the barcode up on MusicBrainz and files the exact release. When several pressings share the barcode, the scan card asks you to choose one. Scanning works with the Music feature turned off. See [Scanning → Media types](scanning.md#media-types).

## Track lists and multi-disc releases

The Music detail page keeps the MusicBrainz medium hierarchy. Multi-disc releases remain separated by medium and vinyl-style track positions such as `A1`, `A2`, `B1` are stored as text instead of being forced into simple integers.

Each track can retain its MusicBrainz recording identity, artist credit and duration.

## Artwork

After adding an exact release, Shelf asks Cover Art Archive for artwork associated with that MusicBrainz release. A front image is preferred. Existing Shelf cover artwork is never overwritten by a refresh.

Music artwork is shown square and uncropped wherever Shelf shows a cover: Browse, Home, share pages, the list view and other thumbnails, the cover review queue, the cover picker, scan cards, and the Music item page, which shows the cover in its header. Books, games and films keep their taller portrait box. In a Browse grid showing all types, a record sits beside taller book covers, so a row can be uneven; pick a music type in the **Type** filter and the grid is uniform.

The creator field is labelled **Artist** for music when you add or edit a release, in Photo Intake, and in Browse's list view when a music type is picked in the **Type** filter.

## Alternate formats

MusicBrainz Release Group identity is stored separately from the exact release identity. If two catalogued releases share a Release Group, Shelf links them using its existing `format` item relationship while preserving each exact release as its own catalogue item.

## Refresh metadata

Members and owners can refresh an exact release from its Music page. Provider-owned release and track metadata is replaced from MusicBrainz while Shelf's catalogue identity remains the same.

## Physical copies

Release metadata does not store condition, acquisition details or provenance. Those belong to Shelf's physical-copy model, so two physical copies of the same pressing can eventually share one music release record while keeping their own copy-specific state.

## Discogs

Discogs is optional exact-pressing enrichment for a Music item. Add a personal access token under **Settings → Integrations → Discogs**, then open a Music item and use the Discogs panel to search concrete releases by title, artist, barcode or catalogue number.

Choosing **Use this pressing** validates the concrete Discogs Release and remembers only that Release ID in Shelf. MusicBrainz remains the canonical release identity, and choosing or clearing a Discogs pressing does not replace the MusicBrainz release.

Shelf does not permanently copy the Discogs API response into its release metadata. The panel can load fresh Discogs details on demand and links back to the selected release with attribution. Discogs artwork is not imported, and condition, acquisition details and provenance continue to belong to Shelf's physical-copy records rather than to the Discogs selection.
