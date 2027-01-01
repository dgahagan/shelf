# Shelf

[![Release](https://img.shields.io/github/v/release/dgahagan/shelf)](https://github.com/dgahagan/shelf/releases)
[![Docker Pulls](https://img.shields.io/docker/pulls/dangahagan/shelf)](https://hub.docker.com/r/dangahagan/shelf)
[![CI](https://github.com/dgahagan/shelf/actions/workflows/test.yml/badge.svg)](https://github.com/dgahagan/shelf/actions/workflows/test.yml)
[![Unit tests](https://img.shields.io/badge/unit%20tests-32022%20passing-brightgreen)](https://github.com/dgahagan/shelf/actions/workflows/test.yml)
[![E2E tests](https://img.shields.io/badge/e2e%20tests-2885%20passing-brightgreen)](https://github.com/dgahagan/shelf/actions/workflows/test.yml)
[![License: AGPL-3.0](https://img.shields.io/github/license/dgahagan/shelf)](LICENSE)
[![Translation status](https://hosted.weblate.org/widget/shelf-library/svg-badge.svg)](https://hosted.weblate.org/engage/shelf-library/)

A self-hosted home library catalog with barcode scanning, multi-mode scanning workflows, automatic metadata lookup, cover art, and collection management — all in a single Docker container.

<p align="center">
  <a href="https://github.com/dgahagan/shelf/releases/download/v0.182.0/shelf-promo-1080p.mp4">
    <img src="screenshots/promo.webp" width="800" alt="Shelf promo — a barcode is scanned and the book is added; one photo of a stack of 11 books becomes a list to approve, read from the spines by AI; a wall of covers grows to take in board games, puzzles, magazines, music, movies and video games; then the Shelf name with the line: Everything on your shelf, on your own server">
  </a>
</p>

<p align="center"><em>Scan a barcode, or photograph the whole stack and let AI read the spines. Books, games, music, movies: Shelf keeps track of it all.</em><br>
<a href="https://github.com/dgahagan/shelf/releases/download/v0.182.0/shelf-promo-1080p.mp4">Get the full video</a> (47 seconds, with sound)<br>
<sub>Music: "Clear Air" by Kevin MacLeod (<a href="https://incompetech.com">incompetech.com</a>), licensed under <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a></sub></p>

## Why Shelf?

Most home library apps are cloud-hosted, mobile-only, or require you to manually enter every book. Shelf takes a different approach:

- **Scan and done** — point your phone camera at a barcode or use a USB/Bluetooth barcode scanner and the book is cataloged in seconds, complete with cover art, author, series info, and description. Works out of the box with any scanner that sends Enter after the barcode (most do by default), and camera scanning works on iPhones and iPads as well as Android
- **Bulk-add from a photo** — snap a picture of a full shelf, a stack, or books laid face-up, and a vision model reads the spines and recognizes the covers. Review the candidate list — each row carries the ISBN read off a back cover, a per-row media type, and a marker on rows the model recognized rather than read — then import them all. Set a row to DVD or Video Game and it is looked up on TMDb or IGDB at confirm, not merely filed, on an exact title match. Works with the Anthropic API, any OpenAI-compatible endpoint, or a fully local Ollama model
- **The barcode decides the media type** — an ISBN is a book even if the dropdown still says DVD, and a game UPC reaches IGDB even if it says Book. Leave it on **Auto** and scan a mixed pile; the card says what it detected and why, and says plainly when a record came back thin — because a provider key is missing, was rejected, is rate-limiting you right now, has no source for that format yet, or simply had no match
- **8 scan modes** — Add, Wishlist, Lend, Return, Move, Inventory, Lookup, and Quick Rate. The scan tab adapts to whatever you're doing: adding new items, lending to a friend, reorganizing shelves, or auditing a room
- **Title search** — don't have a barcode? Search by title across Open Library (books), TMDb (movies and TV), IGDB (video games), and BoardGameGeek (board games) and add directly from results. Like the scan card, the result box says *why* it is empty — a rejected key, a rate-limited provider, one that could not be reached — so "No books found" means only that the provider answered and had nothing
- **Add by hand** — a title is the only field required, for anything no lookup can find: a self-published book, a burned CD, a niche import, something you made yourself. Every media type, no barcode needed, and reachable from Home, from an empty title search, from a mistyped barcode, and from any item's page
- **Zero cloud dependency** — runs entirely on your network in a single Docker container with a SQLite database. Your data never leaves your home
- **Works on any device** — responsive web UI that works on phones, tablets, and desktops. No app store required
- **Multi-user, several libraries** — share with your household by sending an invite link, as an owner, member or viewer. One server can hold several separate libraries — yours, a friend's, the kids' — each private to its own members, and you switch between the ones you belong to from the account menu. A child can have a reading history with no login: an owner or member adds them as a **reader**, and the reader's guardians record their reading by *reading as* them from the account menu, with a banner naming the reader and one click back. A story read together is recorded once for everyone who heard it. See [Libraries & members](docs/user-guide/libraries-and-sharing.md) and [Users & roles → Readers](docs/user-guide/users-and-roles.md#readers)
- **Search by the words you remember** — in any order, without minding accents, punctuation or small words, and the best match comes first. See [Search tips](docs/user-guide/browse-and-search.md#search-tips)
- **Search across your libraries** — in more than one library? Browse can search them all at once, and a scan says when another of your libraries already owns that barcode, so the family stops buying the same book twice. Only the title, author and type cross over, and an item marked private never does. See [Browse & search](docs/user-guide/browse-and-search.md#searching-all-your-libraries)
- **More than books** — catalog audiobooks, eBooks, DVDs, CDs, comics, manga, video games, board games, and jigsaw puzzles. Link physical and digital formats together
- **Video game support** — scan UPC barcodes for modern games or search IGDB by title for retro cartridges (Atari 2600, NES, SNES, etc.). Cover art, publisher, series, and platform tracking with a customizable platform list
- **Lend with confidence** — track who borrowed what with the Lend/Return scan modes and a "Lent Out" filter on the browse page. Note what you borrowed from a friend or a public library too, and get a reminder before it is due
- **Shelf audits** — start an audit of a shelf or the whole library, scan from any device (or several at once, or after a reload), and finish for a report: found, moved here, seen elsewhere, on loan, missing and unexpected. Mark the missing copies; the next scan of one clears it. See [Audits](docs/user-guide/audits.md)
- **Find duplicates** — owners see records filed twice, by ISBN/barcode or by title and author, side by side, pick the one to keep and merge the rest into it. Every copy on record, tag, loan and audit entry is kept: two records with one copy each become one record with two copies, and Shelf asks when it cannot tell how many you own. "Not duplicates" hides a group until a new record joins it, and Restore brings it back. See [Items → Duplicates](docs/user-guide/items.md#duplicates-and-merging)
- **Delete without fear** — deleting an item or removing a copy moves it to Trash with its tags, loans, copies and history intact. Members restore one item or a whole selection in one click; owners empty it, prompted once rows pass a retention window (180 days by default). Nothing is deleted on a timer
- **Know what you own** — ISBNdb integration estimates your collection's value and generates a location-grouped, print-ready valuation report for insurance documentation

## Screenshots

| Browse | Scan (Add Mode) |
|--------|-----------------|
| ![Browse](screenshots/browse.png) | ![Scan](screenshots/scan.png) |

| Scan (Lend Mode) | Item Detail |
|-------------------|-------------|
| ![Lend](screenshots/scan-lend.png) | ![Detail](screenshots/detail.png) |

| Stats | Admin Logs |
|-------|------------|
| ![Stats](screenshots/stats.png) | ![Logs](screenshots/logs.png) |

| Valuation Report | Browse (Tag Filter) |
|------------------|---------------------|
| ![Valuation Report](screenshots/valuation-report.png) | ![Tag Filter](screenshots/browse-tag-filter.png) |

| Photo Intake | Series |
|--------------|--------|
| ![Photo Intake](screenshots/photo-intake.png) | ![Series](screenshots/series.png) |

| Wrap-up |
|---------|
| ![Wrap-up](screenshots/wrapup.png) |

## Documentation

Full docs live in [`docs/`](docs/README.md):

- [Installation](docs/installation.md) · [Configuration](docs/configuration.md) · [HTTPS & reverse proxy](docs/https-and-reverse-proxy.md) · [Upgrading & backups](docs/upgrading-and-backups.md)
- **User guide:** [Getting started](docs/user-guide/getting-started.md) · [Scanning](docs/user-guide/scanning.md) · [Photo Intake](docs/user-guide/photo-intake.md) · [Browse](docs/user-guide/browse-and-search.md) · [Items](docs/user-guide/items.md) · [Locations](docs/user-guide/locations.md) · [Series](docs/user-guide/series.md) · [Lending](docs/user-guide/lending.md) · [Wishlist & Store Mode](docs/user-guide/wishlist-and-store-mode.md) · [Sharing (public links)](docs/user-guide/sharing.md) · [Stats & valuation](docs/user-guide/stats-and-valuation.md) · [Import & export](docs/user-guide/import-and-export.md) · [Integrations](docs/user-guide/integrations.md) · [Libraries & members](docs/user-guide/libraries-and-sharing.md) · [Users & roles](docs/user-guide/users-and-roles.md) · [Homelab integration](docs/homelab-integration.md)
- [FAQ](docs/faq.md) · [Troubleshooting](docs/troubleshooting.md) · [Development](docs/development.md) · [Architecture](docs/architecture.md) · [Roadmap](docs/roadmap.md)

## Quick Start

```bash
docker compose up -d
```

Open `https://localhost:18888` and create your account (the server admin and owner of your first library) and pick a feature profile via the setup wizard. That's it.

The official image is [`dangahagan/shelf`](https://hub.docker.com/r/dangahagan/shelf), built and published from this repository by GitHub Actions. Every release from 0.78.0 on carries a signed build provenance attestation, which you can check with the GitHub CLI:

```bash
gh attestation verify oci://index.docker.io/dangahagan/shelf:X.Y.Z --repo dgahagan/shelf
```

### Configuration

Create a `.env` file alongside `docker-compose.yml` for host-specific config:

```bash
# Add your machine's IP so you can access Shelf from other devices
CERT_SAN=IP:192.168.1.100,DNS:shelf,DNS:localhost
```

| Variable | Default | Description |
|----------|---------|-------------|
| `CERT_SAN` | `DNS:shelf,DNS:localhost` | TLS certificate Subject Alternative Names |
| `SHELF_BASE_PATH` | *(unset)* | URL sub-path Shelf is served under, behind a proxy that strips it (Home Assistant ingress, several apps on one host), e.g. `/shelf`. Letters, digits and `. _ ~ - /` only; anything else stops the container at startup. See [Serving under a sub-path](docs/configuration.md#serving-under-a-sub-path) |
| `SECRET_KEY` | *(auto-generated)* | JWT signing key. If unset, generated at `data/signing.key` (0600) on first start; an existing key from before 0.30 is moved there from the database on the first start after upgrading, so sessions survive. Set it explicitly to run several instances against one database |
| `SHELF_SESSION_DAYS` | `7` | How long a login lasts, in whole days (`1`–`365`). A session in use is renewed past half its length. An invalid value logs a warning and uses 7 |
| `SHELF_ENCRYPTION_KEY` | *(auto-generated)* | Encryption key for stored API credentials. Auto-generated at `data/encryption.key` if not set — never stored in the DB, so backups contain ciphertext only. Set it (e.g. `openssl rand -hex 32`) so the data directory alone can't decrypt credentials |

### Data

All persistent data lives in `./data/` (bind-mounted into the container):

```
data/
  shelf.db        — SQLite database
  covers/         — cached cover images
  certs/          — auto-generated TLS certificates
  encryption.key  — key for credentials stored in the DB (unless
                    SHELF_ENCRYPTION_KEY is set)
  signing.key     — signs login sessions (unless SECRET_KEY is set)
  shelf_before_restore_*.db
                  — libraries saved before a restore
```

Keep both key files out of shared copies. The database holds no key material,
so a database backup is ciphertext without anything that opens it — but a copy
of this whole directory carries the keys next to the data they protect.

## Features

### Scanning and Metadata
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
- **Music by release, not by title** — a **Music** page searches MusicBrainz by title, artist, barcode or catalogue number and catalogues the exact pressing: country, date, label, catalogue number, packaging and medium, with real track lists across multiple discs. Vinyl, Cassette, CD and Digital Music. Two pressings of one album stay distinct and are linked to each other automatically. Artwork is shown square and uncropped, and you can pick from the front, back and disc images of that exact release. A music item you entered by hand can be matched to its exact release later, and you choose which of its fields MusicBrainz replaces. See [Music](docs/user-guide/music.md)
- **Periodicals as publication plus issue** — a magazine run is one publication with many issues, not many unrelated rows. Scan a 977 barcode (13, 15 or 18 digits) in Add or Wishlist and Shelf resolves the publication from its ISSN, keeping the add-on; the issue number and date stay yours to confirm. When the barcode does not resolve, search for the magazine by title instead. An issue without a barcode, such as an academic journal's, is added by hand. An issue can list its articles, and the search finds it by them. See [Periodicals](docs/user-guide/periodicals.md)
- **Manga as its own media type** — in the book family, so it carries an ISBN, belongs to a series, and filters separately from comics
- **Retail barcodes on the edit form** — the Identifiers section takes a UPC/EAN as well as an ISBN, with the same camera scanner. UPC-A is canonicalised to EAN-13 and checksummed; 978/979 Bookland codes are refused, because they belong in the ISBN field. See [Editing barcodes](docs/user-guide/editing-barcodes.md)
- **Video game support** — scan UPC barcodes for modern games or search IGDB by title for retro cartridges. Platform tracking with a customizable platform list (30+ platforms from Atari 2600 to PS5)
- **Board game support** — scan a board game's barcode (matched to BoardGameGeek through GameUPC) or search BoardGameGeek by title. Players, play time, minimum age, designers and box art per printing, with a link back to BGG
- **Jigsaw puzzles** — brand, number of pieces and your own picture of the box, filled in by hand or started from the barcode's product name. Filter Browse by size, and mark a puzzle as Want to Do, In progress or Completed

### Scan Modes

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

### Photo Intake

<p align="center">
  <img src="screenshots/photo-intake.png" width="700" alt="Photo Intake — reviewing books detected from a shelf photo">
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

### Collection Management
- **Choose your features** — the setup wizard starts you on Minimal, Standard or Everything, **Help me choose** suggests a set from your answers to three questions, and Settings → Features turns any optional part (Lending, Sharing, Valuation, Price alerts, Release radar, Photo Intake, Collector tools, the integrations, …) on or off later, one at a time or by applying a profile. A feature that is off leaves the pages you use, and its data is kept for when it comes back. See [Configuration → Features](docs/configuration.md#features)
- **Home overview** — Shelf opens on a page that answers "what is happening in my library?": catalogue, owned and wishlist totals, what is lent out, missing covers, a media-type breakdown, recent additions, and your own strips: In progress, Up next (a short list you put in order yourself) and Want to read, watch or play. Browse stays the place for searching, filtering and bulk editing. See [Home](docs/user-guide/home.md)
- **Filter and search** — by media type, location (with or without the places inside it), status (read, watched, played), your own star rating, ownership, lending status, source (which sync, provider or import an item arrived from), and free text
- **Notice bell** — a dot in the header when something new needs you: borrow requests, overdue loans, price drops, new volumes or a newer Shelf. Each person has their own, for each library. See [Home](docs/user-guide/home.md#the-notice-bell)
- **Reading tracking** — want-to-read, reading, paused, did-not-finish and read with start/finish dates, a default status for a scanning session, and your own half-star rating (tap the stars on the item page, or right after a Quick Rate scan). Re-reads are reads of their own: **Read again** starts a new one, and the item page lists every read with its dates, which you can edit, delete or add to. A reading journal keeps dated progress (pages, minutes or percent), notes and quotes on each read, with a Journal page across every item and an Update button on Home's In progress strip. Each person in a library keeps their own status, dates, rating, reads and journal; a rating never shows to other members or on a share link, and a journal never shows to anyone else. A reader (a child with no login) has their own too, seen only by their guardians
- **Custom tags** — free-form tags (`signed`, `first-edition`, whatever you like) as chips on the item page and its edit page, applied to many items at once from the Browse bulk bar, with a tag filter and an optional Tags column on Browse. Owners rename, scope and delete tags in Settings, which shows how many items carry each. Set **default tags** for a scanning session on Scan, Shelf Fill or Photo Intake and every item you add is tagged as it arrives, with suggestions for the media type you are scanning
- **Synopses** — item descriptions fetched automatically on add, plus a one-click backfill for your existing catalog (Open Library, Google Books, Hardcover)
- **Stats dashboard** — a yearly reading goal with its progress on Home, books read per year and per month (last 12 months, re-reads included), a histogram of your own ratings, collection growth, top authors, and value-over-time charts (server-rendered SVG, no JS)
- **Wrap-ups** — a shareable image of a month or a year: what you finished, what was added, the top author and a grid of covers. Drawn in your browser and never stored or published; download it, or share it from your phone. Under the image, a closer look at your own reading: your goal, re-reads, what you did not finish, your top rated, longest and shortest books, books per month, and your journal. Only you see it (a reader's, only their guardians), and it is never in the image. In January, Stats also links to last year's wrap-up ("2025 in Books"). See [Stats → Wrap-ups](docs/user-guide/stats-and-valuation.md#wrap-ups)
- **Locations** — organize by room, shelf, or any system you like, and nest them: a shelf inside a bookcase inside a room. Rename or move a location and everything beneath it follows. Each location has its own page, and you can print a QR label for a box or shelf that opens it. See [Locations](docs/user-guide/locations.md)
- **Shelf Fill** — pick a room, bookcase or shelf and it stays selected while you scan item after item onto it. A catalogued edition moves at once; one that is not catalogued yet goes through the normal Add pipeline first. Start a **session** to keep what you filed, put a scan aside to decide later, and finish it or come back to it on any device. See [Shelf Fill](docs/user-guide/shelf-fill.md)
- **Physical copies** — own two of something and track them apart: add a copy on the item page, give each its own location, condition, acquired date, source, price, provenance and barcode. When one is donated, sold, given away, replaced or lost, record it: Shelf stops counting that copy and keeps its history. When the copy marked primary goes, the next one is promoted and the item's location follows it. A copy recorded by mistake can be removed: it goes to Trash with its details, not away for good
  - **Copy labels** — with Collector tools on, give each copy its own barcode in bulk or one at a time, print the codes on Avery 5160 or L7160 sheets, and scan a copy label in any Scan mode: Inventory and Move act on that exact copy, Lookup names it, Add reports the copy you already own. See [Copy labels](docs/user-guide/labels.md)
  - **Duplicate finder** — with Collector tools on, owners find records filed twice — by ISBN/barcode or by title and author — and merge them; every copy on record is kept
- **Trash** — deleted items and removed copies wait in Trash (account menu → Library) with everything attached to them: restore brings them back exactly as they were (tick several and **Restore selected** to bring them back at once), and scanning one in Lend, Move or any other existing-item mode says *In Trash* and offers Restore instead of acting on it. Owners delete permanently or empty what has passed the retention window, and get a dismissable banner when there is something to empty. See [Items → Trash](docs/user-guide/items.md#trash)
- **Arrange a shelf** — any location gets an Arrange page where you put the physical copies in the order they actually sit in, by dragging them or with Move up and Move down buttons, or order them automatically by title, creator, series, release or issue. The order belongs to the copy, so duplicates stay distinct and can sit side by side
- **Related media groups** — connect the different forms of one work (a novel, its audiobook, its film adaptation) as `format`, `related` or `adaptation`. Every item shows its whole group in a panel on the item page, with direct links marked apart from the ones reached through a third item; members search the catalogue to add a relationship, viewers see the group read-only. The item page also lists the editions you have, with where each stands and how to open it. A group is the connected set of links, so linking A to B and B to C presents all three. Matching is manual by design. See [Related Media](docs/related-media.md)
- **Game platforms** — customizable list of platforms, add your own for niche or retro systems
- **Authors as links** — every author on an item page links to everything by that person: `Martin Fowler, Kent Beck` is two authors, a translator is shown as one (*Ken Liu · translator*), and `J.R.R.` and `J. R. R. Tolkien` are the same author. Browse filters to one author and combines it with any other filter. The authors field stays exactly as stored — fix a mis-split by editing it. See [Items](docs/user-guide/items.md#whats-on-the-page)
- **Digitization** — copying your discs and tapes to a server? Mark each DVD, CD, record and cassette as digitized, checked or skipped, with a note such as "disc 2 missing", one at a time or many at once. Browse then lists what is left, by location. You keep the record by hand: Shelf does not connect to the server. See [Items → Digitization](docs/user-guide/items.md#digitization)
- **Trip list** — going away? Shelf suggests books you own, have at home and have not read, the next volume of each series first, and keeps one packing list for the library, sorted by location. Off until you turn it on. See [Trip list](docs/user-guide/trip-list.md)
- **Checkout system** — lend to borrowers with the Lend scan mode, filter by "Lent Out" in browse
- **What you borrowed** — mark a book that belongs to a friend or a public library, with the lender and a due date. It does not count as yours, and Shelf reminds you to bring it back. See [Lending → What you borrowed](docs/user-guide/lending.md#what-you-borrowed)
- **Borrow requests** — a viewer of your library asks to borrow an item from its page, with a note; an owner or member approves (which records the loan, with a due date) or declines with a reply, and each person's Borrowing page lists their own requests and the loans to them across every library they belong to. See [Lending → Borrow requests](docs/user-guide/lending.md#borrow-requests)
- **Loan reminders** — overdue loans get a red badge, and an optional daily digest (ntfy or webhook) tells you before a loan is due and nags you once it is late, sent to whoever lent each item when they have their own notification URL on the Account page, else to the server-wide URL under Settings → Library → Lending for a library a server admin belongs to
- **Wishlist** — a list of what you want, kept alongside your catalog. Owning and wishing are separate: an item can also be neither — a book you read from the library stays in your catalog, with its reading history, without being owned or wished for
- **Series tracking** — a Series page groups your library by series with position numbers, flags likely gaps, and (with Hardcover configured) checks a book series against Hardcover's full list and adds missing volumes to your wishlist in one click. It can also look up the series of books that have none, by ISBN. Each series has its own page that lists which volumes you own, have on your wishlist, or are missing, and the Series page is searchable by name. Once you have started a series, Shelf names your next volume in it. Each series can carry its own synopsis, written inline or fetched from Hardcover. Rename a series (renaming onto an existing name merges the two — the quick fix for duplicate series records left by metadata lookup) or disband it entirely, right from the series card
- **Release radar** — watch a book series (or every complete one at once) and Shelf checks Hardcover daily for newly announced volumes: an Upcoming releases page lists them by date with one-click wishlisting, and a daily digest goes to each owner's and member's own ntfy or webhook URL. See [Series → Watching for new volumes](docs/user-guide/series.md#watching-for-new-volumes)
- **Saved searches** — save Browse's filters and sort order under a name and open them again later, with any new items that match. Each person has their own in each library. See [Saved searches](docs/user-guide/browse-and-search.md#saved-searches)
- **Bulk editing** — select multiple items in Browse to move them, change type or status, add them to or remove them from the wishlist, set and clear their series, add and remove a tag, mark them private, or record discs and tapes as digitized in one go. The items stay selected for the next change
- **Private items** — owners and members can mark an item *Owners and members only*, one at a time or from the Browse bulk bar. The library's viewers, public share links and API tokens then never see it; owners and members see a Private badge. See [Users & roles → Private items](docs/user-guide/users-and-roles.md#private-items)
- **Share what you have finished** — let your library see "Finished by Alex, Sam" on an item, if you want to. Each person turns it on for themselves, for each library, and it is off until they do. Only the library's owners and members see the names. See [Share what you have finished](docs/user-guide/libraries-and-sharing.md#share-what-you-have-finished)
- **Gift mode** — let chosen family see your wishlist as gift ideas and claim presents, without you ever seeing who claimed what. An owner ticks **Can see gift ideas** for a viewer on the Sharing page; claims never show to the library's owners or members, on any page, export or API. See [Gift ideas](docs/user-guide/wishlist-and-store-mode.md#gift-ideas)
- **Choose your columns** — Browse's list view has a column picker (rating, value, series, publisher, year, pages, language, added date, platform, ISBN/UPC, and more), on top of the author/type/location/status shown by default; the choice is remembered per browser, not per account
- **Valuation report** — location-grouped, print-ready report of your collection's list-price value for insurance documentation ([print view](screenshots/valuation-report-print.png)); prices via ISBNdb
- **Price alerts** — Shelf checks the list price of wishlisted books nightly through ISBNdb and sends each library's owners and members a digest when one drops past your threshold; list price, not used-market price. See [Price alerts](docs/user-guide/wishlist-and-store-mode.md#price-alerts)
- **Buy links** — wishlisted books and the missing volumes of a series can show Bookshop.org and Amazon links carrying your own affiliate tags, and an untagged Open Library link that supports the Internet Archive; Shelf earns nothing, and nothing shows until you enter a tag or tick Open Library under Settings → Library → Buy links. See [Buy links](docs/user-guide/wishlist-and-store-mode.md#buy-links)
- **Custom links** — add your own "look it up" links to every item page, such as your public library or another app you host, with the title, author, ISBN or barcode filled in. See [Custom links](docs/user-guide/settings.md#custom-links)
- **Display currency** — pick from 20 currencies under Settings → Collection and every value surface follows. This is formatting, not conversion: Shelf never converts amounts between currencies, so the figure ISBNdb returns is the figure shown
- **CSV import/export** — bulk operations and backups
- **Portable archive** — export your whole collection as a single zip (items, tags, the location tree, game platforms, series, your reads, checkouts, physical copies, private items, **and your cover art**) and merge it back into a Shelf instance that reads the archive's format version without refetching a single cover. No credentials or instance-specific data are included, so it's the safe way to move servers or hand your library to someone else — unlike a database backup, which carries password hashes and encrypted API keys but no covers at all. Importing previews first: you see how many items are new, how many are already yours, how each duplicate was matched (exactly on ISBN or UPC, or heuristically on title and author), and you can leave parts of the archive out before anything is written. Trash travels too: what you deleted arrives in Trash on the other side, with its deletion date, and an import never moves a live item to Trash
- **Goodreads, StoryGraph, LibraryThing & Libib migration** — upload your library export as-is (LibraryThing and Libib in beta); the format is auto-detected, reading statuses and owned/wishlist flags are mapped, star ratings come across from Goodreads, StoryGraph and LibraryThing (filling in only where you have none), and covers are fetched automatically
- **Audible library import** — upload an export from audible-cli or Libation; each title becomes an audiobook with its narrator, length and ASIN, re-imports match on the ASIN, and an audiobook already synced from Audiobookshelf is matched instead of duplicated. Shelf never signs in to Audible
- **Store Mode (offline PWA)** — scan barcodes in a shop with no signal and get an instant Owned / On wishlist / Not in library verdict for books, discs, games and music, or search your titles; unknown books queue on-device and are added to your wishlist automatically when Store is open online. It can link to eBay's sold items, so you see what a used one sold for (see [Store Mode](#store-mode-offline-pwa))

### Integrations
- **[Hardcover](https://hardcover.app)** — bidirectional reading status sync with each reader's own Hardcover account, with ratings and finish dates going both ways (coming in, Hardcover only fills what you have not set) and your Hardcover reads brought in with their dates; import your library, discover new books
- **[Audiobookshelf](https://www.audiobookshelf.org)** — sync selected libraries from your Audiobookshelf server, link physical + digital formats, jump straight to an item in ABS from its Shelf page, and import the books each reader finished there into their own reading history
- **[IGDB](https://www.igdb.com)** — video game metadata, cover art, and platform info via Twitch developer credentials (free)
- **[BoardGameGeek](https://boardgamegeek.com)** — board game metadata and box art (players, play time, age, designers), via a free BGG XML API token; [GameUPC](https://gameupc.com) maps a board game's barcode to its BGG entry
- **[RomM](https://romm.app)** — sync a self-hosted RomM server's digital game library. A RomM game gets its own record rather than being matched onto a physical cartridge you already own; link the two yourself. See [RomM](docs/romm.md)
- **[Komga](https://komga.org)** — sync a self-hosted Komga server's digital comics and manga, matching on ISBN where one exists. A library's Comic/Manga kind is kept apart from Shelf's own media type, so it never reclassifies an item you catalogued by hand. See [Komga](docs/komga.md)
- **[ISBNdb](https://isbndb.com)** — collection valuation with list prices for insurance documentation, and wishlist price alerts
- **Homelab integration** — API tokens and `/api/v1/stats` for Homepage, Homarr and Home Assistant, and a documented JSON API. See [Homelab integration](docs/homelab-integration.md) and [API](docs/API.md)

### Store Mode (Offline PWA)

<p align="center">
  <img src="screenshots/store-mode.gif" width="420" alt="Store Mode demo — three ISBNs checked in turn, returning Owned, On wishlist, and Not in library with the unknown book queued for sync">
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

### Sharing

Create public read-only links under Settings → Data → Sharing — a **wishlist
link** for gift ideas or a **collection link** for browsing. Anyone with the
URL sees titles, authors, covers, and series only (never locations, loans,
values, notes, or ISBNs, and never an item marked private), and a link serves
covers only for its own items.
Links are unguessable 128-bit tokens, rate-limited, marked `noindex`, and
revocable at any time. A link can also expire after 7, 30 or 90 days or a
year, if you choose that when you create it.
To let family claim presents without you seeing who claimed what, use
[gift ideas](docs/user-guide/wishlist-and-store-mode.md#gift-ideas) instead.

### Administration
- **Role-based access** — owner, member and viewer roles in each library, plus a server-admin flag for accounts, integrations, backups and logs
- **Invite links** — single-use, expiring links that let someone create an account or join with the role you chose; no email server needed
- **Light and dark theme** — Shelf follows your device, or each user's choice in Account → Theme
- **Translated interface** — English, French, German, Italian and Simplified Chinese, following the browser or each user's choice in Account → Language. [Help translate on Weblate](https://hosted.weblate.org/engage/shelf-library/); the [translators](TRANSLATORS.md) are credited by language
- **Sign-in by your proxy** — optional: let Authelia or Authentik sign people in with a header, for accounts that already exist ([setup](docs/https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik))
- **Web log viewer** — monitor auth events, sync activity, and errors from the browser
- **HTTPS** — self-signed TLS certificates generated on first run
- **Backup/restore** — database backup and restore from the settings page, with optional passphrase-encrypted (AES) backup downloads that are safe to store off-site. A backup is checked before it replaces anything, and the library it replaces is kept so you can [undo the restore](docs/upgrading-and-backups.md#undo-a-restore)
- **Hardened by default** — strict Content-Security-Policy (no `unsafe-inline`/`unsafe-eval`, no CDNs), CSRF protection on all mutating requests, write-only API credentials in Settings, encrypted credential storage

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.12, FastAPI, SQLite (WAL mode) |
| Frontend | Jinja2, HTMX, Alpine.js, Tailwind CSS |
| Auth | bcrypt, JWT in HTTP-only cookies, `Secure` whenever the browser connects over HTTPS; bearer tokens on `/api/v1`, read-only unless allowed to make changes |
| Container | Docker, non-root user, self-signed HTTPS |

## Roles

| Role | Can do |
|------|--------|
| **Owner** | Everything a member can, plus: members and invites, the library's name, locations, borrowers, tag rename/scope/delete, bulk ops, duplicates, CSV and archive import, share links, delete permanently / empty Trash, add a guardian to any reader, and adopt or delete a reader left with none |
| **Member** | Add/edit items, delete to Trash and restore, scan (all modes), covers (find/upload/paste URL/remove, and the cover review queue), checkout/checkin, approve or decline borrow requests, apply tags, mark items private and record what is digitized (one item or a Browse selection), add readers and record for the ones they guard |
| **Viewer** | Browse, search, set their own status (read, watched, played), rating, reading journal, reading goal, Up Next list and saved searches, ask to borrow an item, export CSV, view stats, and see gift ideas if an owner allows it — never an item marked private |

Roles are per library. A **server admin** (a flag on the account, not a role) runs the server: server-wide settings, integrations, features, users, libraries, backups and logs. It grants no access to a library's items. Upgrading turns every admin into a server admin and owner, every editor into a member. See [Users & roles](docs/user-guide/users-and-roles.md).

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

## Development

See [docs/development.md](docs/development.md) for the full guide and [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR. The essentials:

```bash
# Rebuild after code changes
docker compose build && docker compose up -d

# View logs
docker compose logs -f shelf

# Access the database
sqlite3 data/shelf.db

# Rebuild the Tailwind stylesheet after changing templates or static/js
# (all JS/CSS is vendored locally — no CDNs; requires node/npx)
make css
```

### QA Pipeline

Shelf ships with a `Makefile` that orchestrates a two-pass local QA workflow — no CI/CD required.

**One-time setup:**

```bash
pip install -r requirements-dev.txt
make install-playwright   # downloads headless Chromium
```

**Common targets:**

| Target | What it does |
|--------|-------------|
| `make test` | Unit and integration tests (pytest, excludes E2E) |
| `make test-cov` | Unit tests with line coverage of `app/`, missing lines per file (reports only; not on any gate) |
| `make test-e2e` | Playwright E2E browser tests against a live local server |
| `make test-contract` | Live UPC Item DB contract check — spends one trial lookup; run at release, never on a gate |
| `make test-all` | `test` and `test-e2e` |
| `make check-deps` | `pip-audit` vulnerability scan of the locked dependency set (`requirements.txt`) |
| `make lock` | Regenerate the hashed `requirements*.txt` locks from the `.in` files |
| `make check-lock` | Fail if a lock (versions or hashes) is not what `make lock` produces |
| `make check-lock-selftest` | Prove `check-lock` fails on an invented hash |
| `make pin-base` | Refresh the Dockerfile's base-image digest pin to the tag's current one |
| `make check-base-image` | Fail if the Dockerfile's base-image digest is not the tag's current one |
| `make check-workflows` | Lint that every workflow action is pinned by commit SHA and that each workflow sets Python and Node once |
| `make check-actions` | Fail unless every pinned action's SHA is the commit its version tag points at |
| `make check-licenses` | License compliance report |
| `make check-secrets` | Scan tracked files for accidentally hardcoded secrets |
| `make check-csrf` | Lint that raw `fetch()` calls send the CSRF token and that event streams open through `shelfStream()` |
| `make check-base-path` | Lint that every URL a template or script emits carries `SHELF_BASE_PATH` |
| `make check-conflicts` | Lint that no tracked text file holds a line left by a git merge conflict |
| `make check-colours` | Lint that every colour follows the light and the dark theme |
| `make check-deleted` | Lint that every read of `items` goes through `items_live`, and every read of `item_copies` through `copies_live` |
| `make check-alpine` | Verify templates stay compatible with the Alpine CSP build, and that the script load order in `<head>` is intact |
| `make check-sw-version` | Verify the service worker's cache version matches what it caches |
| `make check-tests` | Lint the test suite's own conventions |
| `make check-ruff` | Python lint (ruff): unused imports and variables, redefinitions, syntax errors |
| `make checks` | All of the checks above |
| `make report-review` | Code review report via Claude agent |
| `make report-security` | Security audit report via Claude agent |
| `make report-test` | Test coverage audit report via Claude agent |
| `make reports` | All three reports |
| `make qa` | Full Pass 1: `test-all` → `checks` → `reports` |
| `make fix` | Pass 2a: interactive Claude session reads reports and applies fixes |
| `make verify` | Pass 2b: re-run all tests after fixes |
| `make release-check` | Alias for `make qa` |
| `make install-hooks` | Install a pre-push git hook that runs `make test-all` |

**Typical pre-release workflow:**

```bash
make qa          # run tests, checks, and generate reports
# review reports/CODE_REVIEW_*.md, SECURITY_AUDIT_*.md, TEST_AUDIT_*.md
make fix         # Claude reads reports and applies fixes interactively
make verify      # confirm all tests still pass
```

Reports land in `reports/` with today's date (e.g. `reports/CODE_REVIEW_2026-03-27.md`) and are gitignored — they're regenerated each QA cycle, so keep a copy elsewhere if you want to compare against a previous run.

Report targets default to `claude-sonnet-4-6`. Override with `MODEL=` for a deeper pre-release audit:

```bash
make reports MODEL=claude-opus-4-6
```

## Supporting Shelf

Shelf is free, and it takes no donations. Bug reports, ideas and a star on
GitHub are the thanks — they are also what make it better.

If you would still like to give something, please give it to the
[Internet Archive](https://archive.org/donate). It runs
[Open Library](https://openlibrary.org), where most of Shelf's book data and
cover images come from, so every scan leans on its servers. Your local library
is an equally good choice. If you buy books, the optional Open Library
[buy link](docs/user-guide/wishlist-and-store-mode.md#buy-links) sends you to
Open Library's own shop links, which support the Archive too.

## License

[AGPL-3.0](LICENSE) — free to use, self-host, and modify. If you offer a
modified version of Shelf as a network service, you must make your changes
available under the same license.
