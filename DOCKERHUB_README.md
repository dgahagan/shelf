# Shelf

A self-hosted home library catalog — scan barcodes or photograph whole shelves, and Shelf fetches metadata and cover art, tracks lending, series and reading, and works offline in a bookstore. Single Docker container, SQLite, no cloud.

<p align="center">
  <img src="https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/demo.gif" width="800" alt="Photo Intake demo — a shelf photo is analyzed by AI vision and the books are imported with covers and metadata">
</p>

<p align="center"><em>Photo Intake: snap a shelf, AI reads the spines, books land in your library with covers and metadata.</em></p>

## Quick Start

Runs on `linux/amd64` and `linux/arm64` (Raspberry Pi 4/5 on a 64-bit OS): each release tag carries both.

```bash
mkdir -p shelf-data
docker run -d \
  --name shelf \
  -p 18888:18888 \
  -v ./shelf-data:/data:z \
  dangahagan/shelf:latest
```

Open **https://localhost:18888** and create your account (the server admin and owner of your first library) and pick a feature profile via the setup wizard. That's it.

> **Note:** By default Shelf serves HTTPS with a self-signed certificate generated on first run. Your browser will show a certificate warning — this is expected. Click through to proceed. Behind a reverse proxy that terminates TLS, set `SHELF_TLS=off` to serve plain HTTP to the proxy instead.

## Docker Compose (Recommended)

Create a `docker-compose.yml`:

```yaml
services:
  shelf:
    image: dangahagan/shelf:latest
    container_name: shelf
    ports:
      - "18888:18888"
    environment:
      - CERT_SAN=${CERT_SAN:-DNS:shelf,DNS:localhost}
    volumes:
      - ./data:/data:z
    restart: unless-stopped
```

Then run:

```bash
docker compose up -d
```

### Environment Variables

Create a `.env` file in the same directory as your `docker-compose.yml`:

```bash
# Add your machine's hostname or IP so other devices on your network
# can access Shelf without certificate warnings
CERT_SAN=IP:192.168.1.100,DNS:shelf,DNS:localhost
```

| Variable | Default | Description |
|----------|---------|-------------|
| `CERT_SAN` | `DNS:shelf,DNS:localhost` | TLS certificate Subject Alternative Names. Add your machine's IP or hostname so other devices can connect |
| `SECRET_KEY` | *(auto-generated)* | JWT signing key. If unset, generated at `data/signing.key` (0600) on first start; an existing key from before 0.30 is moved there from the database on the first start after upgrading, so sessions survive. Set it explicitly to run several instances against one database |
| `SHELF_SESSION_DAYS` | `7` | How long a login lasts, in whole days (`1`–`365`). A session in use is renewed past half its length. An invalid value logs a warning and uses 7 |
| `SHELF_ENCRYPTION_KEY` | *(auto-generated)* | Encryption key for stored API credentials. Auto-generated at `/data/encryption.key` if not set. Set it explicitly (e.g. `openssl rand -hex 32`) so the data directory alone can't decrypt credentials |
| `SHELF_TLS` | `on` | `on` serves HTTPS with a self-signed certificate. `off` serves plain HTTP for a TLS-terminating reverse proxy — without a proxy, plain HTTP loses the camera scanner and offline Store Mode. Any other value stops the container at startup |
| `SHELF_TRUST_PROXY` | *(unset)* | The reverse proxy's address as Shelf sees it: comma-separated IPs or CIDRs (e.g. `127.0.0.1` for a same-host proxy, `172.17.0.1` under `docker run -p`). Forwarded headers are honoured only from these peers; unset trusts `127.0.0.1`. The legacy `1`, or any value that is not an address list, is ignored with a startup warning. Leave unset without a proxy. Proxy sign-in needs single addresses written out: not `*`, not a network |
| `SHELF_TRUSTED_PROXY_AUTH` | *(unset — off)* | `1` lets an authenticating proxy (Authelia, Authentik) sign users in with a header, trusted only from the addresses in `SHELF_TRUST_PROXY`. The proxy **must strip** any copy of the header the browser sent, and no other client may arrive from the proxy's address. Accounts must already exist. See [Sign-in by your proxy](https://github.com/dgahagan/shelf/blob/main/docs/https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik) |
| `SHELF_PROXY_AUTH_HEADER` | `Remote-User` | The header that names the user, for proxy sign-in (Authentik: `X-authentik-username`). A credential or forwarding header name keeps proxy sign-in off |
| `SHELF_PROXY_AUTH_ADMINS` | *(unset — off)* | `1` lets a server admin sign in by the proxy's header. Off, a server admin signs in directly on Shelf's own port |
| `SHELF_BASE_PATH` | *(unset)* | URL sub-path Shelf is served under, behind a proxy that strips it (Home Assistant ingress, several apps on one host), e.g. `/shelf`. Letters, digits and `. _ ~ - /` only; anything else stops the container at startup. See [Serving under a sub-path](https://github.com/dgahagan/shelf/blob/main/docs/configuration.md#serving-under-a-sub-path) |

## Persistent Data

All data is stored in a single volume mounted at `/data`:

```
data/
  shelf.db        — SQLite database (your entire catalog)
  covers/         — cached cover images
  certs/          — auto-generated TLS certificates
  encryption.key  — key for API credentials stored in the DB
                    (unless SHELF_ENCRYPTION_KEY is set)
  signing.key     — signs login sessions (unless SECRET_KEY is set)
  shelf_before_restore_*.db
                  — libraries a restore replaced, newest three
```

Keep both key files out of anything you share. The database itself holds no
key material.

**Backups:** Copy the `data/` directory, or use the built-in backup/restore feature in Settings — with an optional passphrase, backup downloads are AES-encrypted and safe to store off-site. Shelf checks a backup before it replaces anything, and keeps the library it replaces so you can [undo the restore](https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md#undo-a-restore).

## Screenshots

| Browse | Scan (Add Mode) |
|--------|-----------------|
| ![Browse](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/browse.png) | ![Scan](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/scan.png) |

| Scan (Lend Mode) | Item Detail |
|-------------------|-------------|
| ![Lend](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/scan-lend.png) | ![Detail](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/detail.png) |

| Stats | Admin Logs |
|-------|------------|
| ![Stats](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/stats.png) | ![Logs](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/logs.png) |

| Valuation Report | Browse (Tag Filter) |
|------------------|---------------------|
| ![Valuation Report](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/valuation-report.png) | ![Tag Filter](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/browse-tag-filter.png) |

## Features

### Scanning and Cataloging
- **Camera barcode scanning** on mobile — tap to scan ISBNs and UPCs, on iPhone and iPad as well as Android (EAN-13, EAN-8, UPC-A, UPC-E, and Code 128 copy labels). Also available from an item's edit form, for correcting a single wrong ISBN
- **USB/Bluetooth scanner support** — works with any scanner that sends Enter after the barcode
- **Photo intake** — bulk-add from a photo of your shelves; a vision model (Anthropic API, any OpenAI-compatible endpoint, or fully local Ollama) reads the spines and you confirm before import. Rows typed DVD or Video Game are looked up on TMDb or IGDB at confirm, on an exact title match
- **Title search** — search Open Library, TMDb (movies and TV, with each series' seasons), IGDB, or BoardGameGeek by title when you don't have a barcode
- **Add by hand** — a title is the only field required, for anything no lookup can find: a self-published book, a burned CD, a niche import, something you made yourself. Every media type, no barcode needed, and reachable from Home, from an empty title search, from a mistyped barcode, and from any item's page
- **Cascading metadata lookup** — Open Library, Hardcover, Google Books, and more, with national libraries consulted first for German, French, Italian, Dutch, Portuguese, Polish, Hungarian and Chinese-language ISBNs; audiobook covers and details by ASIN from Audnexus
- **Cover art pipeline** — automatically fetches covers from multiple sources, with manual upload or a pasted image URL as a fallback, plus a cover review queue for everything the automatic sweep cannot reach (discs, games, music) with a remembered "not available" verdict
- **Store Mode (offline PWA)** — scan in a bookstore with no signal and get an instant Owned / On wishlist / Not in library verdict; unknown books queue on-device and land on your wishlist when Store is open online

### 8 Scan Modes

| Mode | What it does |
|------|-------------|
| **Add** | Scan barcodes to add items with full metadata lookup |
| **Wishlist** | Scan at a bookstore to save items you want |
| **Lend** | Select a borrower, then scan items to check them out |
| **Return** | Scan items to check them back in |
| **Move** | Select a target location, then batch-scan items to relocate them |
| **Inventory** | Select a location and scan what is there: each scan confirms the item or moves it here. Start an audit to record the scans — from any device, across a reload — and finish it for a report: Found, Moved here, Seen elsewhere, On loan, Missing and Unexpected, with copies you can mark missing. Counts physical copies, so a book with copies in two rooms is expected in both; a scan that cannot say *which* copy reports instead of moving one |
| **Lookup** | Scan to check if an item is in your collection — no changes made |
| **Quick Rate** | Scan to mark items read, watched or played, then rate them with half-stars on the spot |

### Media Types
- Books, audiobooks, eBooks, magazines, DVDs, Blu-rays, vinyl, cassettes, CDs, digital music, comics, manga, video games, and board games
- **Music by release, not by title** — search MusicBrainz by title, artist, barcode or catalogue number and catalogue the exact pressing: country, date, label, catalogue number, packaging, and real track lists across multiple discs. Two pressings of one album stay distinct and link to each other. Artwork is shown square and uncropped
- **Periodicals as publication plus issue** — a magazine run is one publication with many issues; a 977 barcode resolves it from its ISSN
- Link physical and digital formats together, and connect a novel to its audiobook or its film adaptation as a related-media group — the whole group shows on every item in it, and you build it by hand; only an Audiobookshelf sync, an Audible import and the pressings of one album add links by themselves
- Video game support with IGDB metadata and 30+ platforms (Atari 2600 to PS5)
- Board game support — scan a barcode (matched through GameUPC) or search BoardGameGeek by title; players, play time, minimum age, designers and box art per printing

### Collection Management
- Choose your features — pick Minimal, Standard or Everything in the setup wizard, let **Help me choose** suggest a set from your answers to three questions, then turn any optional part (Lending, Sharing, Valuation, Price alerts, Release radar, Collector tools, the integrations, …) on or off in Settings → Features; data is kept while a feature is off
- Homelab integration — read-only API tokens and a `/api/v1/stats` document for Homepage, Homarr and Home Assistant dashboards, and a documented read-only JSON API for items, loans, series and upcoming releases
- Home overview — totals, what is lent out, missing covers, a media-type breakdown, recent additions and your own strips: In progress, Up next (a short list you put in order yourself) and Want to read, watch or play, with Browse kept for searching and bulk editing
- Filter and search by media type, location (with or without the places inside it), status (read, watched, played), your own star rating, ownership, lending status, source (which sync, provider or import an item arrived from), custom tags, and author — every author on an item page is a link to everything by that person, co-authors and translators each counted on their own
- Shelf Fill — keep one shelf selected and scan item after item onto it, in a session you can put scans aside in, finish and pick up again on any device; Arrange puts the copies on a shelf in the order they really sit in, by dragging or with Move up and Move down buttons, or sorts them by title, creator, series, release or issue
- Physical copies — own two of something and track them apart: add a copy on the item page, give each its own location, condition, acquired date, source, price, provenance and barcode. When one is donated, sold, given away, replaced or lost, record it: Shelf stops counting that copy and keeps its history. When the copy marked primary goes, the next one is promoted and the item's location follows it. With Collector tools, assign each copy a generated barcode, print the codes on Avery label sheets, scan a label in any Scan mode to act on that exact copy, and find records filed twice and merge them, keeping every copy
- Trash — deleting an item or removing a copy moves it to Trash with its tags, loans, copies and history intact; members restore one item or a selection, owners empty it, prompted once rows pass a retention window (180 days by default)
- Reading tracking — want-to-read, reading, paused, did-not-finish and read with start/finish dates, a default status for a scanning session, and your own half-star rating; re-reads are reads of their own, and the item page lists every read with its dates; a reading journal keeps dated progress, notes and quotes on each read, with a Journal page and an Update button on Home; each person in a library keeps their own, a rating never shows on a share link, and a journal never shows to anyone else; a reader (a child with no login) has their own too, seen only by their guardians
- Series tracking — grouped by series with position numbers, gap detection, and one-click "add missing volumes to wishlist" via Hardcover for book series; a lookup that fills in missing series from Hardcover; a page per series that labels each volume owned, wishlisted or missing; your next volume in each series you have started; a searchable series list; series synopses, plus rename/merge/disband from the series card
- Release radar — watch a book series and Shelf checks Hardcover daily for newly announced volumes, lists them on an Upcoming releases page, and sends a daily ntfy/webhook digest to each owner and member of the library
- Stats dashboard — a yearly reading goal with its progress on Home, books read per year and per month (last 12 months, re-reads included), a histogram of your own ratings, collection growth, top authors, and value-over-time charts
- Wrap-ups — a shareable image of a month or a year: what you finished, what was added, the top author and a grid of covers, drawn in your browser and never stored or published. Under the image, a closer look at your own reading: your goal, re-reads, what you did not finish, your top rated, longest and shortest books, books per month, and your journal. Only you see it (a reader's, only their guardians), and it is never in the image.
- Locations — organize by room, shelf, or any system you like, and nest them: a shelf inside a bookcase inside a room. Each location has its own page, and you can print a QR label for a box or shelf that opens it
- Digitization — mark each DVD, CD, record and cassette as copied to your server, checked or skipped, with a note, one at a time or many at once; Browse then lists what is left, by location. You keep the record by hand: Shelf does not connect to the server
- Trip list — suggests unread books to take on a trip and keeps the library's packing list. Off until you turn it on
- Checkout system — lend to borrowers and track who has what, with overdue badges and an optional daily reminder digest (ntfy/webhook), sent to whoever lent the item when they have their own notification URL, else to the server-wide URL for a library a server admin belongs to
- Borrow requests — a viewer asks to borrow an item, with a note; an owner or member approves (recording the loan) or declines with a reply, and a Borrowing page shows each person their requests and loans across their libraries
- Wishlist — a list of what you want, alongside your catalog; an item can also be neither owned nor wished for, keeping its reading history
- Public share links — read-only wishlist or collection pages for gift ideas, revocable anytime, optionally expiring; a link never shows an item marked private
- Gift mode — let chosen family see your wishlist as gift ideas and claim presents, without you ever seeing who claimed what
- Goodreads, StoryGraph, LibraryThing, Libib & Audible (audible-cli or Libation) import — upload your export as-is (LibraryThing and Libib in beta); format auto-detected, covers fetched automatically, and Goodreads, StoryGraph and LibraryThing star ratings fill in where you have none
- Custom tags — free-form tags (`signed`, `first-edition`, …) on the item and edit pages or applied in bulk from Browse, with a tag filter and an optional Tags column on Browse, a tag manager in Settings (rename, scope, delete, counts), and default tags for a scanning session on Scan, Shelf Fill or Photo Intake
- Saved searches — save Browse's filters and sort order under a name and open them again later, with any new items that match; each person has their own in each library
- Bulk editing — select items in Browse to move them, change type or status, add to or remove from the wishlist, set and clear series, add and remove a tag, mark them private, or record discs and tapes as digitized in one go
- Valuation report — location-grouped, print-ready collection value report for insurance (via ISBNdb)
- Price alerts — Shelf checks the list price of wishlisted books nightly through ISBNdb and sends each library's owners and members a digest when one drops past your threshold; list price, not used-market price
- Buy links — wishlisted books and missing series volumes can show Bookshop.org and Amazon links carrying your own affiliate tags, and an untagged Open Library link that supports the Internet Archive; nothing shows until you enter a tag or tick Open Library
- Display currency — 20 currencies for every value surface (formatting, not conversion)
- CSV import/export, plus a portable archive — export the whole collection as one zip **including physical copies and cover art** and merge it into a Shelf instance that reads the archive's format version without refetching a cover

### Multi-User
- **Light and dark theme** — your device's, or each user's choice
- **Translated interface** — English, French, German, Italian and Simplified Chinese, following the browser or each user's choice. [Help translate on Weblate](https://hosted.weblate.org/engage/shelf-library/)
- **Several libraries** — one server can hold several separate libraries, each private to its members; switch between yours from the account menu
- **Readers** — a child can have a reading history with no login: an owner or member adds them as a reader, and the reader's guardians record their reading by *reading as* them from the account menu, with a banner naming the reader and one click back. A story read together is recorded once for everyone who heard it
- **Search across your libraries** — in more than one library? Browse can search them all at once, and a scan says when another of your libraries already owns that barcode. Only the title, author and type cross over, and an item marked private never does
- **Invite links** — single-use, expiring links let someone create an account or join a library with the role you chose; no email server needed
- **Private items** — owners and members can mark an item *Owners and members only*, one at a time or in bulk from Browse; the library's viewers, share links and API tokens then never see it
- Roles are per library:
  - **Owner** — members and invites, locations, borrowers, tag rename/scope/delete, bulk ops, imports, share links, delete permanently / empty Trash, plus everything a member can do
  - **Member** — add/edit items, delete to Trash and restore, scan, manage covers, apply tags, mark items private, record what is digitized, checkout/checkin, approve borrow requests, add readers and record for the ones they guard
  - **Viewer** — browse, search, set their own status (read, watched, played), rating, reading journal, reading goal, Up Next list and saved searches, ask to borrow, export, view stats, and see gift ideas if an owner allows it — never an item marked private
- **Server admin** — a flag on the account, not a library role: server-wide settings, integrations, users, libraries, backups and logs. Upgrading makes every admin a server admin and owner, and every editor a member

## Optional Integrations

Shelf works fully out of the box with no API keys. These optional integrations add extra features — configure them in the Settings page after setup:

| Service | What it adds | Free? |
|---------|-------------|-------|
| [Hardcover](https://hardcover.app) | Reading status sync (each reader connects their own account), with ratings and finish dates both ways and your Hardcover reads brought in, richer metadata, series gap checks, release radar for new volumes, Discover page | Yes |
| [Audiobookshelf](https://www.audiobookshelf.org) | Sync selected audiobook libraries, link physical + digital formats, import the books each reader finished there | Yes |
| [IGDB](https://dev.twitch.tv/console) (Twitch) | Video game metadata, cover art, platform info — on UPC scan, title search, and Photo Intake confirm | Yes |
| [RomM](https://romm.app) | Sync a self-hosted RomM server's digital game library | Yes |
| [Komga](https://komga.org) | Sync a self-hosted Komga server's digital comics and manga | Yes |
| [BoardGameGeek](https://boardgamegeek.com) | Board game metadata and box art — on barcode scan (with [GameUPC](https://gameupc.com)), title search and cover search | Yes |
| [Discogs](https://www.discogs.com/settings/developers) | Pick the exact pressing of a Music item | Yes |
| [TMDb](https://www.themoviedb.org) | DVD/Blu-ray metadata for films, TV series and seasons — from UPC barcodes and title search; films also on Photo Intake confirm | Yes |
| [ISBNdb](https://isbndb.com) | Collection valuation with market prices; wishlist price alerts | Paid |
| [Anthropic](https://console.anthropic.com) | Photo Intake spine recognition (best accuracy) | Pay-per-use |
| [OpenAI-compatible](https://platform.openai.com) | Photo Intake via any OpenAI Chat Completions endpoint (OpenAI, OpenRouter, vLLM, LM Studio…) | Pay-per-use / free |
| [Ollama](https://ollama.com) | Photo Intake with a fully local vision model | Free |

## Updating

```bash
docker compose pull
docker compose up -d
```

Or with `docker run`:

```bash
docker pull dangahagan/shelf:latest
docker stop shelf && docker rm shelf
docker run -d --name shelf -p 18888:18888 -v ./shelf-data:/data:z dangahagan/shelf:latest
```

Your data in the `/data` volume is preserved across updates.

- **Update check** — optional and off by default: once a day Shelf asks GitHub whether a newer version exists and tells server admins on Home. **Check now** asks once, also while it is off

The image declares a Docker health check against `/health`, so `docker ps` shows the container as `healthy` or `unhealthy`, and Compose `depends_on: condition: service_healthy` can wait for it.

## Tags

| Tag | Description |
|-----|-------------|
| `latest` | Latest stable release |
| `x.y` | Latest patch of a minor line (e.g., `0.10`) |
| `x.y.z` | Specific version (e.g., `0.10.1`) |

## Verifying the Image

The official image is [`dangahagan/shelf`](https://hub.docker.com/r/dangahagan/shelf), built and published from [dgahagan/shelf](https://github.com/dgahagan/shelf) by GitHub Actions. Every release from 0.78.0 on carries a signed build provenance attestation, which you can check with the GitHub CLI:

```bash
gh attestation verify oci://index.docker.io/dangahagan/shelf:X.Y.Z --repo dgahagan/shelf
```

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.12, FastAPI, SQLite (WAL mode) |
| Frontend | Jinja2, HTMX, Alpine.js, Tailwind CSS |
| Auth | bcrypt, JWT in HTTP-only cookies, `Secure` whenever the browser connects over HTTPS; read-only bearer tokens on `/api/v1` |
| Container | Non-root user, self-signed HTTPS |

## Links

- **Source code:** [github.com/dgahagan/shelf](https://github.com/dgahagan/shelf)
- **Issues:** [github.com/dgahagan/shelf/issues](https://github.com/dgahagan/shelf/issues)
