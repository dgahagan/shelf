# Shelf documentation

Shelf is a self-hosted home library catalog: scan barcodes or photograph whole
shelves, and Shelf fetches metadata and cover art, tracks lending, series and
reading, and works offline in a bookstore. One Docker container, one SQLite
file, no cloud.

New here? Start with **[Installation](installation.md)**, then
**[Getting started](user-guide/getting-started.md)**.

## Setup

| Doc | What it covers |
|---|---|
| [Installation](installation.md) | Docker Compose / `docker run`, first launch, data directory, ports |
| [Configuration](configuration.md) | Environment variables, the Settings page, where each option lives |
| [HTTPS & reverse proxy](https-and-reverse-proxy.md) | The self-signed cert, trusting it on phones, running behind a proxy, Store Mode requirements |
| [Upgrading & backups](upgrading-and-backups.md) | Updating the image, what a backup contains, restore, rolling back |

## User guide

| Doc | What it covers |
|---|---|
| [All features](features.md) | Everything Shelf can do, in one place, and where its data comes from |
| [Getting started](user-guide/getting-started.md) | Setup wizard, your first scan, the main screens |
| [Go to page](user-guide/page-launcher.md) | The page launcher: the Go to page button and Ctrl/Cmd+K |
| [Home](user-guide/home.md) | The collection overview Shelf opens on, and how it differs from Browse |
| [Scanning](user-guide/scanning.md) | Camera and USB/Bluetooth scanners, the 8 scan modes, media-type detection and Auto, title search, Add by hand |
| [Editing barcodes](user-guide/editing-barcodes.md) | Scanning or typing a retail UPC/EAN on the item edit page |
| [Photo Intake](user-guide/photo-intake.md) | Bulk-add from a shelf photo: vision backends, tiling, cost, reviewing results |
| [Browse & search](user-guide/browse-and-search.md) | Filters, saved searches, views, sorting, tags, bulk editing |
| [Creator links](user-guide/creator-captions.md) | The creator link under each Browse card, and when it stays plain text |
| [RomM platform filter](user-guide/romm-platform-filter.md) | Filtering Browse by the RomM platform an item is saved under |
| [Items](user-guide/items.md) | The item page, editing, covers, synopses, status (read, watched, played), locations, digitization, merging |
| [Reading journal](user-guide/journal.md) | Dated progress, notes and quotes on each read; the Journal page; progress from Home; who sees it |
| [Music](user-guide/music.md) | Cataloguing exact releases from MusicBrainz: formats, track lists, multi-disc, identifiers |
| [Periodicals](user-guide/periodicals.md) | Magazines and journals as publication plus issue, by barcode or by hand, and what a 977 barcode resolves to |
| [Locations](user-guide/locations.md) | Nested locations: creating, moving, renaming and deleting them, the page of each one, printing QR labels, and what a full path means |
| [Finding a copy](user-guide/finding-a-copy.md) | Find this copy: one copy's recorded location, its parents and its neighbours in Arrange order |
| [Shelf Fill](user-guide/shelf-fill.md) | Rapid placement: keep a shelf selected and scan items onto it one after another |
| [Trip list](user-guide/trip-list.md) | Suggestions for which books to take on a trip, and the library's shared packing list |
| [Copy labels](user-guide/labels.md) | Barcodes for individual copies: assigning codes, printing Avery label sheets, what each Scan mode does with one |
| [Audits](user-guide/audits.md) | Shelf and whole-library audits from Scan → Inventory: the report, marking copies missing, what clears a mark |
| [Series](user-guide/series.md) | Series page, search, each series' own page, your next volume, gaps, Hardcover completeness checks, release radar (watched series, upcoming releases), rename/merge/disband |
| [Lending](user-guide/lending.md) | Borrowers, Lend/Return modes, borrow requests and the Borrowing page, overdue tracking, reminder notifications |
| [Wishlist & Store Mode](user-guide/wishlist-and-store-mode.md) | Building a wishlist; gift ideas with secret claims; price alerts; the offline bookstore PWA |
| [Sharing (public links)](user-guide/sharing.md) | Public read-only wishlist and collection links |
| [Stats & valuation](user-guide/stats-and-valuation.md) | Stats dashboard, ISBNdb valuation, the insurance report, display currency |
| [Import & export](user-guide/import-and-export.md) | CSV, Goodreads/StoryGraph/LibraryThing/Libib migration, Audible library import, portable archive, database backup |
| [Integrations](user-guide/integrations.md) | Hardcover, Audiobookshelf, IGDB, TMDb, ISBNdb, Google Books, vision providers — what each adds and how to connect it; importing the books you finished in Audiobookshelf |
| [RomM](romm.md) | Connecting a self-hosted RomM server for digital games |
| [Komga](komga.md) | Connecting a self-hosted Komga server for digital comics and manga |
| [Kavita](kavita.md) | Connecting a self-hosted Kavita server for ebooks |
| [Homelab integration](homelab-integration.md) | API tokens, the `/api/v1/stats` document, Homepage and Home Assistant recipes |
| [API](API.md) | The `/api/v1` surface: items, loans, series, upcoming, the schema |
| [Libraries & members](user-guide/libraries-and-sharing.md) | Several libraries on one server: creating one, invite links, owner / member / viewer, readers, switching, leaving |
| [Users & roles](user-guide/users-and-roles.md) | Owner / member / viewer, server admins, readers (a child's reading history with no login, guardians, Reading as), adding users, the Account page (profile, password, language, the page the installed app opens on, API tokens, your Hardcover account, Audiobookshelf key and notification URL), what is per-user, the log viewer |
| [Settings](user-guide/settings.md) | The five Settings sections and what lives in each |

## Help

| Doc | What it covers |
|---|---|
| [FAQ](faq.md) | Short answers to the common questions |
| [Troubleshooting](troubleshooting.md) | Certificate warnings, camera not starting, metadata misses, thin scan records, upgrade problems |

## Project

| Doc | What it covers |
|---|---|
| [Development](development.md) | Running from source, tests, lints, the Makefile, project layout |
| [Architecture](architecture.md) | Request path, middleware, data model, metadata pipeline, background jobs |
| [Physical copies](item-copies.md) | The `item_copies` model, and how the item's own location field still drives the primary copy |
| [Related Media](related-media.md) | Linking a work to its other formats, related items and adaptations; how a group is derived rather than stored |
| [Contributing](../CONTRIBUTING.md) | How to report bugs and send changes |
| [Security policy](../SECURITY.md) | Reporting vulnerabilities; hardening posture |
| [Roadmap](roadmap.md) | Where Shelf is likely to go next, by theme — direction, not a schedule |
| [Changelog](../CHANGELOG.md) | What changed in each release |
| [Code of conduct](../CODE_OF_CONDUCT.md) | Expected behaviour in project spaces |

Screenshots live in [`../screenshots/`](../screenshots/). The Docker image is
[`dangahagan/shelf`](https://hub.docker.com/r/dangahagan/shelf).
