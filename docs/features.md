# All features

Everything Shelf can do, in one place. New here? Start with the
[README](../README.md) or [Getting started](user-guide/getting-started.md); this page
is the long version. Most of it is optional: the setup wizard asks how much you
want, and **Settings → Features** turns any part on or off later.

**On this page:** [Scanning and Metadata](#scanning-and-metadata) · [Scan Modes](#scan-modes) · [Photo Intake](#photo-intake) · [Collection Management](#collection-management) · [Libraries and people](#libraries-and-people) · [Integrations](#integrations) · [Store Mode (Offline PWA)](#store-mode-offline-pwa) · [Sharing](#sharing) · [Administration](#administration) · [Metadata Sources](#metadata-sources) · [Optional API Keys](#optional-api-keys)

## Scanning and Metadata
- **Camera barcode scanning** on mobile — tap to scan ISBNs and UPCs, from the Scan tab or from an item's edit form when you need to correct one ISBN
- **Scan as fast as you like** — with a hardware scanner or typed codes, scans on Scan and Shelf Fill wait in line and go out in order, and any that got no answer stay listed with **Send again**
- **A sound for each result** on Scan and Shelf Fill — done, look at the screen, or failed — so you can work through a pile without watching it; one switch per device turns them off
- **8 scan modes** — Add, Wishlist, Lend, Return, Move, Inventory, Lookup, and Quick Rate
- **Media-type detection** — the barcode outranks the scan form's dropdown when it is certain; Auto reads the barcode and decides. It reads platform, format, medium and audio wording out of the retail title, and the product category behind it, so a music CD and a PC CD-ROM game are each filed as themselves rather than guessed at against a film database
- **Photo intake** — bulk-add from a photo of your shelves using a vision model, snapped with the phone or webcam or uploaded. Rows typed DVD or Video Game are looked up on TMDb or IGDB at confirm, on an exact title match (see [Photo Intake](#photo-intake))
- **Title search** — search Open Library, TMDb (movies and TV, with each series' seasons), IGDB, or BoardGameGeek by title when you don't have a barcode; an empty result box names the reason when the search failed rather than missed
- **Add by hand** — a title is the only field required, for anything no lookup can find: a self-published book, a burned CD, a niche import, something you made yourself. Every media type, no barcode needed, and reachable from Home, from an empty title search, from a mistyped barcode, and from any item's page
- **Cascading metadata lookup** — Open Library, Hardcover, and Google Books, with national bibliographies consulted first for the groups they cover: German (978-3) ISBNs go to the Deutsche Nationalbibliothek (DNB), French (978-2, 979-10) to the BnF, Italian (978-88, 979-12) to the SBN, Spain-issued (978-84, 979-13) to the Biblioteca Nacional de España (BNE), Dutch (978-90, 978-94) to the KB, Portuguese to PORBASE, Polish (978-83) to the Biblioteka Narodowa, Hungarian (978-615, 978-963) to OSZK NEKTÁR, and Chinese-language ISBNs to NeoDB
- **Edition language** — captured on lookup, editable on items, filterable in Browse; a settings dropdown picks the preferred language for title searches
- **Cover art pipeline** — Open Library, Hardcover, DNB (German ISBNs), Amazon, Google Books, IGDB, Audnexus (audiobooks, by ASIN), and manual search/upload/paste-a-URL/remove, on any item. A **cover review queue** walks every cover-less item one at a time — discs, games and music included, which the automatic sweep deliberately never touches — with the picker inline, and a **Not available** verdict that is remembered so the list converges on zero. Cover search is media-type aware: books search Google Books and Open Library, DVDs the film's TMDb poster set, video games IGDB cover art and artwork, and music the images of its exact release on the Cover Art Archive. The picker reports a missing key, a rejected key, a spent quota, a provider server error and an unreachable provider by name, so "No covers found for this title." is only ever a genuine miss
- **UPC support** — scan DVDs and Blu-rays with TMDb lookup (director and runtime included; DVD, Blu-ray or 4K UHD is recorded when the barcode's title names it; a box whose title names a season, such as *Season 1* or *The Complete Series*, files as that TV season or series; when the barcode's title could be more than one film, TV series or season, you choose), and music, which is detected on Auto. A barcode Shelf can resolve on MusicBrainz brings back the exact release, and when several pressings share it you choose yours; one it cannot resolve is still filed under its own title
- **Music by release, not by title** — a **Music** page searches MusicBrainz by title, artist, barcode or catalogue number and catalogues the exact pressing: country, date, label, catalogue number, packaging and medium, with real track lists across multiple discs. Vinyl, Cassette, CD and Digital Music. Two pressings of one album stay distinct and are linked to each other automatically. Artwork is shown square and uncropped, and you can pick from the front, back and disc images of that exact release. A music item you entered by hand can be matched to its exact release later, and you choose which of its fields MusicBrainz replaces. See [Music](user-guide/music.md)
- **Periodicals as publication plus issue** — a magazine run is one publication with many issues, not many unrelated rows. Scan a 977 barcode (13, 15 or 18 digits) in Add or Wishlist and Shelf resolves the publication from its ISSN, keeping the add-on; the issue number and date stay yours to confirm. When the barcode does not resolve, search for the magazine by title instead. An issue without a barcode, such as an academic journal's, is added by hand. An issue can list its articles, and the search finds it by them. See [Periodicals](user-guide/periodicals.md)
- **Manga as its own media type** — in the book family, so it carries an ISBN, belongs to a series, and filters separately from comics
- **Retail barcodes on the edit form** — the Identifiers section takes a UPC/EAN as well as an ISBN, with the same camera scanner. UPC-A is canonicalised to EAN-13 and checksummed; 978/979 Bookland codes are refused, because they belong in the ISBN field. See [Editing barcodes](user-guide/editing-barcodes.md)
- **Video game support** — scan UPC barcodes for modern games or search IGDB by title for retro cartridges. Platform tracking with a customizable platform list (30+ platforms from Atari 2600 to PS5)
- **Board game support** — scan a board game's barcode (matched to BoardGameGeek through GameUPC) or search BoardGameGeek by title. Players, play time, minimum age, designers and box art per printing, with a link back to BGG
- **Jigsaw puzzles** — brand, number of pieces and your own picture of the box, filled in by hand or started from the barcode's product name. Filter Browse by size, and mark a puzzle as Want to Do, In progress or Completed

## Scan Modes

| Mode | What it does |
|------|-------------|
| **Add** | Scan barcodes to add items to your collection with full metadata lookup. Scanning or adding something already on your wishlist marks it owned |
| **Wishlist** | Scan at a bookstore to save items you want — adds them to your wishlist |
| **Lend** | Select a borrower, then scan items to check them out |
| **Return** | Scan items to check them back in |
| **Move** | Select a target location, then batch-scan items to relocate them |
| **Inventory** | Select a location and scan what is there: each scan confirms the item or moves it here. Start an audit to record the scans — from any device, across a reload — and finish it for a report: Found, Moved here, Seen elsewhere, On loan, Missing and Unexpected, with copies you can mark missing. Counts physical copies, so a book with copies in two rooms is expected in both; a scan that cannot say *which* copy reports instead of moving one |
| **Lookup** | Scan to check if an item is in your collection — no changes made |
| **Quick Rate** | Scan to mark items read, watched or played, then rate them with half-stars on the spot |

Camera scanning picks its decoder to suit the device: iOS Safari and desktop
webcams (a mouse or touchpad as the main pointer) use ZXing, which reads the
whole 1080p frame; Android and other touch devices use html5-qrcode. The scan page and
Store Mode share one engine, so both behave the same everywhere. Retail
barcodes are covered — EAN-13, EAN-8, UPC-A and UPC-E — and so are Shelf's own
Code 128 copy labels, on iPhone and iPad as well. USB and Bluetooth
scanners bypass the camera entirely and work regardless.

## Photo Intake

<p align="center">
  <img src="../screenshots/photo-intake.png" width="700" alt="Photo Intake — reviewing books detected from a shelf photo">
</p>

Snap a photo of a shelf — or of books stacked or laid face-up — and Shelf
reads the spines it can read and recognizes the covers it can't. Open
**Tools → Photo Intake** in the nav, take or upload the photo, and the detected books appear
as an editable candidate list: title, author, the ISBN read off a back cover
if one was in frame, a per-row media type, and a marker on rows identified
from the cover rather than read. Nothing is imported until you confirm.
Rows with an ISBN then get the same lookup a barcode scan does; books are
matched on title and author behind an author-match guard; and a row set to
DVD or Video Game is looked up on TMDb or IGDB, which fills in its year,
description and cover when the title matches the catalogue exactly. The Done
panel shows which rows found no metadata, and marks separately the rows whose
lookup was **declined** because the title did not match.

Configure a vision backend under Settings → Integrations → Photo Intake:

- **Anthropic API** — best accuracy; pay-per-photo (typically a few cents)
- **OpenAI-compatible** — any endpoint that speaks the OpenAI Chat Completions
  API: OpenAI itself, OpenRouter, or a local server (vLLM, LM Studio, LocalAI).
  Set the base URL, an optional API key, and a vision-capable model
- **Ollama** — free and fully local with any vision-capable model
  (gemma3, qwen2.5vl, llama3.2-vision, …); accuracy depends on the model

For high-resolution photos that exceed what the model actually ingests,
Shelf shows a preview of what the model will see and offers to split the
photo into overlapping tiles for better accuracy — with a cost estimate for
each option before anything is sent.

## Collection Management
- **More than books** — catalog audiobooks, eBooks, DVDs, CDs, comics, manga, video games, board games, and jigsaw puzzles. Link physical and digital formats together
- **Search by the words you remember** — in any order, without minding accents, punctuation or small words, and the best match comes first. See [Search tips](user-guide/browse-and-search.md#search-tips)
- **Shelf audits** — start an audit of a shelf or the whole library, scan from any device (or several at once, or after a reload), and finish for a report: found, moved here, seen elsewhere, on loan, missing and unexpected. Mark the missing copies; the next scan of one clears it. See [Audits](user-guide/audits.md)
- **Choose your features** — the setup wizard starts you on Minimal, Standard or Everything, **Help me choose** suggests a set from your answers to three questions, and Settings → Features turns any optional part (Lending, Sharing, Valuation, Price alerts, Release radar, Photo Intake, Collector tools, the integrations, …) on or off later, one at a time or by applying a profile. A feature that is off leaves the pages you use, and its data is kept for when it comes back. See [Configuration → Features](configuration.md#features)
- **Home overview** — Shelf opens on a page that answers "what is happening in my library?": catalogue, owned and wishlist totals, what is lent out, missing covers, a media-type breakdown, recent additions, and your own strips: In progress, Up next (a short list you put in order yourself) and Want to read, watch or play. Browse stays the place for searching, filtering and bulk editing. See [Home](user-guide/home.md)
- **Filter and search** — by media type, location (with or without the places inside it), status (read, watched, played), your own star rating, ownership, lending status, source (which sync, provider or import an item arrived from), and free text
- **Notice bell** — a dot in the header when something new needs you: borrow requests, overdue loans, price drops, new volumes or a newer Shelf. Each person has their own, for each library. See [Home](user-guide/home.md#the-notice-bell)
- **Reading tracking** — want-to-read, reading, paused, did-not-finish and read with start/finish dates, a default status for a scanning session, and your own half-star rating (tap the stars on the item page, or right after a Quick Rate scan). Re-reads are reads of their own: **Read again** starts a new one, and the item page lists every read with its dates, which you can edit, delete or add to. A reading journal keeps dated progress (pages, minutes or percent), notes and quotes on each read, with a Journal page across every item and an Update button on Home's In progress strip. Each person in a library keeps their own status, dates, rating, reads and journal; a rating never shows to other members or on a share link, and a journal never shows to anyone else. A reader (a child with no login) has their own too, seen only by their guardians
- **Custom tags** — free-form tags (`signed`, `first-edition`, whatever you like) as chips on the item page and its edit page, applied to many items at once from the Browse bulk bar, with a tag filter and an optional Tags column on Browse. Owners rename, scope and delete tags in Settings, which shows how many items carry each. Set **default tags** for a scanning session on Scan, Shelf Fill or Photo Intake and every item you add is tagged as it arrives, with suggestions for the media type you are scanning
- **Synopses** — item descriptions fetched automatically on add, plus a one-click backfill for your existing catalog (Open Library, Google Books, Hardcover)
- **Stats dashboard** — a yearly reading goal with its progress on Home, books read per year and per month (last 12 months, re-reads included), a histogram of your own ratings, collection growth, top authors, and value-over-time charts (server-rendered SVG, no JS)
- **Wrap-ups** — a shareable image of a month or a year: what you finished, what was added, the top author and a grid of covers. Drawn in your browser and never stored or published; download it, or share it from your phone. Under the image, a closer look at your own reading: your goal, re-reads, what you did not finish, your top rated, longest and shortest books, books per month, and your journal. Only you see it (a reader's, only their guardians), and it is never in the image. In January, Stats also links to last year's wrap-up ("2025 in Books"). See [Stats → Wrap-ups](user-guide/stats-and-valuation.md#wrap-ups)
- **Locations** — organize by room, shelf, or any system you like, and nest them: a shelf inside a bookcase inside a room. Rename or move a location and everything beneath it follows. Each location has its own page, and you can print a QR label for a box or shelf that opens it. See [Locations](user-guide/locations.md)
- **Shelf Fill** — pick a room, bookcase or shelf and it stays selected while you scan item after item onto it. A catalogued edition moves at once; one that is not catalogued yet goes through the normal Add pipeline first. Start a **session** to keep what you filed, put a scan aside to decide later, and finish it or come back to it on any device. See [Shelf Fill](user-guide/shelf-fill.md)
- **Physical copies** — own two of something and track them apart: add a copy on the item page, give each its own location, condition, acquired date, source, price, provenance and barcode. When one is donated, sold, given away, replaced or lost, record it: Shelf stops counting that copy and keeps its history. When the copy marked primary goes, the next one is promoted and the item's location follows it. A copy recorded by mistake can be removed: it goes to Trash with its details, not away for good
  - **Copy labels** — with Collector tools on, give each copy its own barcode in bulk or one at a time, print the codes on Avery 5160 or L7160 sheets, and scan a copy label in any Scan mode: Inventory and Move act on that exact copy, Lookup names it, Add reports the copy you already own. See [Copy labels](user-guide/labels.md)
  - **Duplicate finder** — with Collector tools on, owners find records filed twice — by ISBN/barcode or by title and author — and merge them; every copy on record is kept
- **Trash** — deleted items and removed copies wait in Trash (account menu → Library) with everything attached to them: restore brings them back exactly as they were (tick several and **Restore selected** to bring them back at once), and scanning one in Lend, Move or any other existing-item mode says *In Trash* and offers Restore instead of acting on it. Owners delete permanently or empty what has passed the retention window, and get a dismissable banner when there is something to empty. See [Items → Trash](user-guide/items.md#trash)
- **Arrange a shelf** — any location gets an Arrange page where you put the physical copies in the order they actually sit in, by dragging them or with Move up and Move down buttons, or order them automatically by title, creator, series, release or issue. The order belongs to the copy, so duplicates stay distinct and can sit side by side
- **Related media groups** — connect the different forms of one work (a novel, its audiobook, its film adaptation) as `format`, `related` or `adaptation`. Every item shows its whole group in a panel on the item page, with direct links marked apart from the ones reached through a third item; members search the catalogue to add a relationship, viewers see the group read-only. The item page also lists the editions you have, with where each stands and how to open it. A group is the connected set of links, so linking A to B and B to C presents all three. Matching is manual by design. See [Related Media](related-media.md)
- **Game platforms** — customizable list of platforms, add your own for niche or retro systems
- **Authors as links** — every author on an item page links to everything by that person: `Martin Fowler, Kent Beck` is two authors, a translator is shown as one (*Ken Liu · translator*), and `J.R.R.` and `J. R. R. Tolkien` are the same author. Browse filters to one author and combines it with any other filter. The authors field stays exactly as stored — fix a mis-split by editing it. See [Items](user-guide/items.md#whats-on-the-page)
- **Digitization** — copying your discs and tapes to a server? Mark each DVD, CD, record and cassette as digitized, checked or skipped, with a note such as "disc 2 missing", one at a time or many at once. Browse then lists what is left, by location. You keep the record by hand: Shelf does not connect to the server. See [Items → Digitization](user-guide/items.md#digitization)
- **Trip list** — going away? Shelf suggests books you own, have at home and have not read, the next volume of each series first, and keeps one packing list for the library, sorted by location. Off until you turn it on. See [Trip list](user-guide/trip-list.md)
- **Checkout system** — lend to borrowers with the Lend scan mode, filter by "Lent Out" in browse
- **What you borrowed** — mark a book that belongs to a friend or a public library, with the lender and a due date. It does not count as yours, and Shelf reminds you to bring it back. See [Lending → What you borrowed](user-guide/lending.md#what-you-borrowed)
- **Borrow requests** — a viewer of your library asks to borrow an item from its page, with a note; an owner or member approves (which records the loan, with a due date) or declines with a reply, and each person's Borrowing page lists their own requests and the loans to them across every library they belong to. See [Lending → Borrow requests](user-guide/lending.md#borrow-requests)
- **Loan reminders** — overdue loans get a red badge, and an optional daily digest (ntfy or webhook) tells you before a loan is due and nags you once it is late, sent to whoever lent each item when they have their own notification URL on the Account page, else to the server-wide URL under Settings → Library → Lending for a library a server admin belongs to
- **Wishlist** — a list of what you want, kept alongside your catalog. Owning and wishing are separate: an item can also be neither — a book you read from the library stays in your catalog, with its reading history, without being owned or wished for
- **Series tracking** — a Series page groups your library by series with position numbers, flags likely gaps, and (with Hardcover configured) checks a book series against Hardcover's full list and adds missing volumes to your wishlist in one click. It can also look up the series of books that have none, by ISBN. Each series has its own page that lists which volumes you own, have on your wishlist, or are missing, and the Series page is searchable by name. Once you have started a series, Shelf names your next volume in it. Each series can carry its own synopsis, written inline or fetched from Hardcover. Rename a series (renaming onto an existing name merges the two — the quick fix for duplicate series records left by metadata lookup) or disband it entirely, right from the series card
- **Release radar** — watch a book series (or every complete one at once) and Shelf checks Hardcover daily for newly announced volumes: an Upcoming releases page lists them by date with one-click wishlisting, and a daily digest goes to each owner's and member's own ntfy or webhook URL. See [Series → Watching for new volumes](user-guide/series.md#watching-for-new-volumes)
- **Saved searches** — save Browse's filters and sort order under a name and open them again later, with any new items that match. Each person has their own in each library. See [Saved searches](user-guide/browse-and-search.md#saved-searches)
- **Bulk editing** — select multiple items in Browse to move them, change type or status, add them to or remove them from the wishlist, set and clear their series, add and remove a tag, mark them private, or record discs and tapes as digitized in one go. The items stay selected for the next change
- **Private items** — owners and members can mark an item *Owners and members only*, one at a time or from the Browse bulk bar. The library's viewers, public share links and API tokens then never see it; owners and members see a Private badge. See [Users & roles → Private items](user-guide/users-and-roles.md#private-items)
- **Share what you have finished** — let your library see "Finished by Alex, Sam" on an item, if you want to. Each person turns it on for themselves, for each library, and it is off until they do. Only the library's owners and members see the names. See [Share what you have finished](user-guide/libraries-and-sharing.md#share-what-you-have-finished)
- **Gift mode** — let chosen family see your wishlist as gift ideas and claim presents, without you ever seeing who claimed what. An owner ticks **Can see gift ideas** for a viewer on the Sharing page; claims never show to the library's owners or members, on any page, export or API. See [Gift ideas](user-guide/wishlist-and-store-mode.md#gift-ideas)
- **Choose your columns** — Browse's list view has a column picker (rating, value, series, publisher, year, pages, language, added date, platform, ISBN/UPC, and more), on top of the author/type/location/status shown by default; the choice is remembered per browser, not per account
- **Valuation report** — location-grouped, print-ready report of your collection's list-price value for insurance documentation ([print view](../screenshots/valuation-report-print.png)); prices via ISBNdb
- **Price alerts** — Shelf checks the list price of wishlisted books nightly through ISBNdb and sends each library's owners and members a digest when one drops past your threshold; list price, not used-market price. See [Price alerts](user-guide/wishlist-and-store-mode.md#price-alerts)
- **Buy links** — wishlisted books and the missing volumes of a series can show Bookshop.org and Amazon links carrying your own affiliate tags, and an untagged Open Library link that supports the Internet Archive; Shelf earns nothing, and nothing shows until you enter a tag or tick Open Library under Settings → Library → Buy links. See [Buy links](user-guide/wishlist-and-store-mode.md#buy-links)
- **Custom links** — add your own "look it up" links to every item page, such as your public library or another app you host, with the title, author, ISBN or barcode filled in, or to a Browse search, with the text you typed. See [Custom links](user-guide/settings.md#custom-links)
- **Display currency** — pick from 20 currencies under Settings → Collection and every value surface follows. This is formatting, not conversion: Shelf never converts amounts between currencies, so the figure ISBNdb returns is the figure shown
- **CSV import/export** — bulk operations and backups
- **Portable archive** — export your whole collection as a single zip (items, tags, the location tree, game platforms, series, your reads, checkouts, physical copies, private items, **and your cover art**) and merge it back into a Shelf instance that reads the archive's format version without refetching a single cover. No credentials or instance-specific data are included, so it's the safe way to move servers or hand your library to someone else — unlike a database backup, which carries password hashes and encrypted API keys but no covers at all. Importing previews first: you see how many items are new, how many are already yours, how each duplicate was matched (exactly on ISBN or UPC, or heuristically on title and author), and you can leave parts of the archive out before anything is written. Trash travels too: what you deleted arrives in Trash on the other side, with its deletion date, and an import never moves a live item to Trash
- **Goodreads, StoryGraph, LibraryThing & Libib migration** — upload your library export as-is (LibraryThing and Libib in beta); the format is auto-detected, reading statuses and owned/wishlist flags are mapped, star ratings come across from Goodreads, StoryGraph and LibraryThing (filling in only where you have none), and covers are fetched automatically
- **Audible library import** — upload an export from audible-cli or Libation; each title becomes an audiobook with its narrator, length and ASIN, re-imports match on the ASIN, and an audiobook already synced from Audiobookshelf is matched instead of duplicated. Shelf never signs in to Audible
- **Store Mode (offline PWA)** — scan barcodes in a shop with no signal and get an instant Owned / On wishlist / Not in library verdict for books, discs, games and music, or search your titles; unknown books queue on-device and are added to your wishlist automatically when Store is open online. It can link to eBay's sold items, so you see what a used one sold for (see [Store Mode](#store-mode-offline-pwa))

## Libraries and people
- **Multi-user, several libraries** — share with your household by sending an invite link, as an owner, member or viewer. One server can hold several separate libraries — yours, a friend's, the kids' — each private to its own members, and you switch between the ones you belong to from the account menu. A child can have a reading history with no login: an owner or member adds them as a **reader**, and the reader's guardians record their reading by *reading as* them from the account menu, with a banner naming the reader and one click back. A story read together is recorded once for everyone who heard it. See [Libraries & members](user-guide/libraries-and-sharing.md) and [Users & roles → Readers](user-guide/users-and-roles.md#readers)
- **Search across your libraries** — in more than one library? Browse can search them all at once, and a scan says when another of your libraries already owns that barcode, so the family stops buying the same book twice. Only the title, author and type cross over, and an item marked private never does. See [Browse & search](user-guide/browse-and-search.md#searching-all-your-libraries)

## Integrations
- **[Hardcover](https://hardcover.app)** — bidirectional reading status sync with each reader's own Hardcover account, with ratings and finish dates going both ways (coming in, Hardcover only fills what you have not set) and your Hardcover reads brought in with their dates; import your library, discover new books
- **[Audiobookshelf](https://www.audiobookshelf.org)** — sync selected libraries from your Audiobookshelf server, link physical + digital formats, jump straight to an item in ABS from its Shelf page, and import the books each reader finished there into their own reading history
- **[IGDB](https://www.igdb.com)** — video game metadata, cover art, and platform info via Twitch developer credentials (free)
- **[BoardGameGeek](https://boardgamegeek.com)** — board game metadata and box art (players, play time, age, designers), via a free BGG XML API token; [GameUPC](https://gameupc.com) maps a board game's barcode to its BGG entry
- **[RomM](https://romm.app)** — sync a self-hosted RomM server's digital game library. A RomM game gets its own record rather than being matched onto a physical cartridge you already own; link the two yourself. See [RomM](romm.md)
- **[Komga](https://komga.org)** — sync a self-hosted Komga server's digital comics and manga, matching on ISBN where one exists. A library's Comic/Manga kind is kept apart from Shelf's own media type, so it never reclassifies an item you catalogued by hand. See [Komga](komga.md)
- **[Kavita](https://www.kavitareader.com)** — add the ebooks of a self-hosted Kavita server to your catalogue and open each one in Kavita. See [Kavita](kavita.md)
- **[TMDb](https://www.themoviedb.org)** — films, TV series and seasons for your DVDs and Blu-rays, from a barcode or a title search
- **[ISBNdb](https://isbndb.com)** — collection valuation with list prices for insurance documentation, and wishlist price alerts
- **Homelab integration** — API tokens and `/api/v1/stats` for Homepage, Homarr and Home Assistant, and a documented JSON API. See [Homelab integration](homelab-integration.md) and [API](API.md)

## Store Mode (Offline PWA)

<p align="center">
  <img src="../screenshots/store-mode.gif" width="420" alt="Store Mode demo — three ISBNs checked in turn, returning Owned, On wishlist, and Not in library with the unknown book queued for sync">
</p>

<p align="center"><em>Standing in the shop: scan, and know instantly whether you already own it.</em></p>

Open **Store** in the nav (or visit `/store`), and Shelf caches your library's
titles, ISBNs and barcodes on the device. From then on, scanning a barcode answers instantly from
the local cache — even with zero signal in a bookstore basement. Books you
scan that aren't in your library are queued on-device and added to your
wishlist (with metadata and cover) the next time Store is open online. Discs,
games and music are checked the same way but never queued, and a title search
finds the DVD you have when the Blu-ray in your hand has another barcode.
If you belong to more than one library, a miss also names any other library
of yours that owns the item, so you don't buy what the family already has.

To install it as an app, use your browser's "Add to Home Screen" while on the
store page. The app opens on Store; each user can choose Home, Browse or Scan
instead on their Account page, but only Store works offline.

**One requirement:** service workers (the offline machinery) only run on an
origin your phone trusts. Options, from simplest to cleanest:

1. **Trust the self-signed cert on your phone** — download the cert from your
   Shelf server and install it (Android: Settings → Security → Install a
   certificate → CA certificate; iOS: install the profile, then enable full
   trust under Settings → General → About → Certificate Trust Settings).
2. **VPN home** (WireGuard/OpenVPN/Tailscale) — the offline cache still does
   the work in the store; the VPN is only needed when syncing.
3. **A real certificate** — reverse proxy with Let's Encrypt, or
   `tailscale cert` for a ts.net HTTPS name. Set `SHELF_TRUST_PROXY` to the
   proxy's address if a proxy sits in front.

Note that `localhost` is always trusted, so store mode works out of the box
for local development.

## Sharing

Create public read-only links under Settings → Data → Sharing — a **wishlist
link** for gift ideas or a **collection link** for browsing. Anyone with the
URL sees titles, authors, covers, and series only (never locations, loans,
values, notes, or ISBNs, and never an item marked private), and a link serves
covers only for its own items.
Links are unguessable 128-bit tokens, rate-limited, marked `noindex`, and
revocable at any time. A link can also expire after 7, 30 or 90 days or a
year, if you choose that when you create it.
To let family claim presents without you seeing who claimed what, use
[gift ideas](user-guide/wishlist-and-store-mode.md#gift-ideas) instead.

## Administration
- **Role-based access** — owner, member and viewer roles in each library, plus a server-admin flag for accounts, integrations, backups and logs
- **Invite links** — single-use, expiring links that let someone create an account or join with the role you chose; no email server needed
- **Light and dark theme** — Shelf follows your device, or each user's choice in Account → Theme
- **Translated interface** — English, French, German, Italian and Simplified Chinese, following the browser or each user's choice in Account → Language. [Help translate on Weblate](https://hosted.weblate.org/engage/shelf-library/); the [translators](../TRANSLATORS.md) are credited by language
- **Sign-in by your proxy** — optional: let Authelia or Authentik sign people in with a header, for accounts that already exist ([setup](https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik))
- **Web log viewer** — monitor auth events, sync activity, and errors from the browser
- **HTTPS** — self-signed TLS certificates generated on first run
- **Backup/restore** — database backup and restore from the settings page, with optional passphrase-encrypted (AES) backup downloads that are safe to store off-site. A backup is checked before it replaces anything, and the library it replaces is kept so you can [undo the restore](upgrading-and-backups.md#undo-a-restore)
- **Hardened by default** — strict Content-Security-Policy (no `unsafe-inline`/`unsafe-eval`, no CDNs), CSRF protection on all mutating requests, write-only API credentials in Settings, encrypted credential storage

## Metadata Sources

Shelf queries free, public APIs to look up book and game information — no API keys needed for core book functionality:

| Source | What it provides | API key required? |
|--------|-----------------|-------------------|
| [Deutsche Nationalbibliothek](https://portal.dnb.de) | German (978-3) ISBNs, consulted before the rest: title, author, publisher, year, language, series; cover art | No |
| [BnF](https://catalogue.bnf.fr) (Bibliothèque nationale de France) | French-language (978-2, 979-10) ISBNs, consulted before the rest: title, subtitle, author, publisher, year, pages, language | No |
| [Servizio Bibliotecario Nazionale](https://opac.sbn.it) | Italian (978-88, 979-12) ISBNs, consulted before the rest: title, subtitle, author, publisher, year, language | No |
| [Biblioteca Nacional de España](https://catalogo.bne.es/view/sru/34BNE_INST) | Spain-issued (978-84, 979-13) ISBNs, consulted before the rest: bibliographic metadata; public SRU, CC0 catalogue metadata | No |
| [KB](https://www.kb.nl) (Koninklijke Bibliotheek) | Dutch (978-90, 978-94) ISBNs, consulted before the rest, from the Nederlandse Bibliografie Totaal | No |
| [PORBASE](https://porbase.bnportugal.gov.pt) (Biblioteca Nacional de Portugal) | Portuguese (978-989, 978-972) ISBNs, consulted before the rest: title, subtitle, author, publisher, year, pages, language; cover art as a last resort | No |
| [Biblioteka Narodowa](https://data.bn.org.pl) (National Library of Poland) | Polish (978-83) ISBNs, consulted before the rest: title, subtitle, author, publisher, year, pages, language | No |
| [OSZK NEKTÁR](https://nektar.oszk.hu) (National Széchényi Library) | Hungarian (978-615, 978-963) ISBNs, consulted before the rest; a record is accepted only when it carries the same ISBN | No |
| [NeoDB](https://neodb.social) | Chinese-language ISBNs (978-7 mainland China; 978-957, 978-986, 978-626 Taiwan; 978-962, 978-988 Hong Kong), consulted before the rest: title, subtitle, author, publisher, year, pages, description; cover art | No |
| [Open Library](https://openlibrary.org) | Title, author, description, cover art, publish info, title search | No |
| [Google Books](https://books.google.com) | Fallback metadata and cover art; magazine title search (and the chosen result's cover) when a 977 barcode does not resolve | No (optional key supported) |
| [Amazon Images](https://www.amazon.com) | Fallback cover art via ISBN | No |
| [UPC Item DB](https://www.upcitemdb.com) | Title lookup from UPC barcodes (games, DVDs) | No |
| [MusicBrainz](https://musicbrainz.org) | Music releases by title, artist, barcode or catalogue number: pressing details, track lists, release groups | No |
| [Cover Art Archive](https://coverartarchive.org) | Artwork for the exact MusicBrainz release of a music item | No |
| [ISSN Portal](https://portal.issn.org) | Periodical publications from an ISSN, resolved from a 977 barcode | No |
| [Audnexus](https://github.com/laxamentumtech/audnexus) | Audible's catalogue by ASIN: audiobook covers, narrator, length, series and synopsis | No |

Metadata lookups send only the ISBN, UPC or ASIN to these services. For a German book with no series, Shelf asks the Deutsche Nationalbibliothek a second time, by the title and author it gave. No personal data, account info, or collection details are transmitted.

## Optional API Keys

Configure in Settings to unlock additional features:

| Service | Enables | Link |
|---------|---------|------|
| **Hardcover** | Reading status sync (each reader connects their own account), with ratings and finish dates both ways and your Hardcover reads brought in, richer metadata, import/export, Discover page, release radar for new volumes in watched series | [hardcover.app](https://hardcover.app) |
| **Google Books** | Optional credentialed metadata, synopsis, and cover requests; anonymous access remains available | [Google Books API](https://developers.google.com/books) |
| **IGDB** (Twitch) | Video game metadata, cover art, and platform info — on UPC scan, title search, and Photo Intake confirm | [dev.twitch.tv/console](https://dev.twitch.tv/console) |
| **BoardGameGeek** | Board game metadata and box art — on UPC scan (with GameUPC), title search, **Find cover** and **Update from BGG**. Board game data courtesy of BoardGameGeek | [boardgamegeek.com/applications](https://boardgamegeek.com/applications) |
| **GameUPC** | Board game barcode → BGG id. Optional key; Auto mode asks it only with one | [gameupc.com](https://gameupc.com) |
| **Discogs** | Pick the exact pressing of a Music item; Shelf keeps only the Discogs release ID | [discogs.com/settings/developers](https://www.discogs.com/settings/developers) |
| **ISBNdb** | Collection valuation with market prices; wishlist price alerts | [isbndb.com](https://isbndb.com) |
| **TMDb** | DVD/Blu-ray metadata for films, TV series and seasons — on UPC scan and title search; films also on Photo Intake confirm | [themoviedb.org](https://www.themoviedb.org) |
| **Anthropic** | Photo Intake — reads spines and recognizes covers (best accuracy) | [console.anthropic.com](https://console.anthropic.com) |
| **OpenAI-compatible** | Photo Intake via any OpenAI Chat Completions endpoint (OpenAI, OpenRouter, vLLM, LM Studio…) | [platform.openai.com](https://platform.openai.com) |
| **Ollama** | Photo Intake with a fully local vision model — no key needed | [ollama.com](https://ollama.com) |
