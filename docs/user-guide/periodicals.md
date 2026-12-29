# Periodicals

Shelf models a periodical as two related things:

- the **publication** — the continuing magazine or serial title;
- the **issue** — one concrete issue in your collection.

This lets *Private Eye*, for example, have a publication page containing many individual issue items without pretending the whole run is one Shelf item.

## Scan a magazine

On **Scan**, in **Add** or **Wishlist** mode, scan a valid 977 serial barcode. You do not need to change the Media Type dropdown first: a 977 barcode opens the periodical confirmation card whatever the dropdown says.

Scanners that read the 2- or 5-digit add-on as part of the code (15 or 18 digits) work too, and Shelf keeps the full code.

The other scan modes (lend, return, move, inventory, lookup, quick rate) do not yet recognise a magazine by its barcode.

Shelf decodes the ISSN from the 977 carrier and asks the ISSN Portal for the publication title and publisher. After a genuine miss it can try Crossref's journal metadata, accepting only an exact, checksum-valid ISSN. This is publication metadata, not proof of a particular issue or print edition; many magazines are not indexed by Crossref. A 2- or 5-digit barcode add-on is preserved separately.

The add-on is **not automatically treated as an issue number**. Publishers use serial variants and supplements differently, so Shelf asks you to confirm whichever issue information is actually printed on the copy:

- volume;
- issue number;
- issue date;
- cover-date label, such as `September 2026` or `Summer Special`.

If the ISSN metadata source is unavailable, the barcode identity is still retained and you can enter the publication title manually on the same card.

Provider errors and rate limits are not treated as misses that justify another lookup. Neither lookup writes an item, fetches artwork, follows result links, or fills the concrete issue fields; **Add confirmed issue** is still required.

If the publication title is missing or wrong, expand **Wrong or missing publication? Search magazines** and search Google Books by magazine title. Choosing a result only refills the confirmation card; Shelf does not add the issue until you review the concrete issue details and submit **Add confirmed issue**. When you do, the chosen result's cover is saved to the new issue. If that image cannot be downloaded, the issue is added without a cover; Shelf does not fall back to a book cover found by title.

When Google Books is rate-limiting requests, rejects the key or cannot be reached, the search says which, and you can search again.

When **Use result** fails, the reason appears under that result. The other results stay, so you can use another one without a new search.

### After you confirm

The page stays where it is, and the confirmation card is replaced by the answer. It says whether the issue was added, was already there, is now owned, or came back from Trash. It links to the issue, and to all issues of the publication. A cover you chose appears on the card a moment later.

If Shelf cannot add the issue, the card says why and keeps everything you typed. Correct it and press **Add confirmed issue** again. If the chosen location was deleted meanwhile, the next try adds the issue without one.

On **Shelf Fill**, a confirmed issue gets the shelf you are filling but no position on it. To place it, scan it again with its barcode's add-on.

## Barcode identity

The 13-digit 977 carrier can be shared by many issues. Shelf therefore does not store it in the ordinary UPC field, which must be unique within your library.

Instead, each periodical issue keeps its own:

- 977 carrier;
- optional 2/5-digit supplement;
- confirmed issue metadata.

A full carrier+supplement is the strongest duplicate identity. Without that, Shelf can fall back to publication + volume + issue number or publication + issue date during confirmation. Two issues that both have a full carrier+supplement, and differ in it, are always separate, even with the same number or date.

When scanning an issue already in Shelf, a full carrier+supplement resolves directly. A carrier-only scan identifies the publication but **never claims to identify one concrete stored issue**, even if there happens to be only one today. That keeps a camera scan which omitted the add-on from turning the next issue into a false duplicate.

## An issue you already have

In **Add** mode, an issue on your wishlist becomes owned and comes off the wishlist. It goes on the location you chose; with none chosen, it keeps the one saved with the wish. This happens as soon as you scan a barcode with its add-on, and the card says *Now owned — was on your wishlist*. If the scan could not tell which issue it is, it happens when you press **Add confirmed issue**, and the card says so.

An issue you already own is left as it is. An issue in Trash is restored when you press **Add confirmed issue**. In **Add** mode, one you did not own also becomes owned, on the location you chose.

## Browse a publication

Open **Explore → Periodicals** from the navigation bar to see continuing publications. Each publication page lists its concrete issues, newest first where dates are known, while retaining issue numbers and barcode supplements separately.

## Physical copies

A periodical issue is a catalogue item. Physical ownership, duplicate copies, condition, provenance and shelf location can use Shelf's physical-copy model independently, so the periodical catalogue does not need to duplicate those concepts.
