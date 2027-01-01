# Shelf

**Everything on your shelf, on your own server.** Shelf is a self-hosted catalog for the things you own: books, comics, music, films, video games, board games and puzzles. Scan a barcode, or photograph a whole shelf, and it fills in the title, the cover and the details.

<p align="center">
  <a href="https://github.com/dgahagan/shelf/releases/download/v0.182.0/shelf-promo-1080p.mp4">
    <img src="https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/promo.webp" width="800" alt="Shelf promo — a barcode is scanned and the book is added; one photo of a stack of 11 books becomes a list to approve, read from the spines by AI; a wall of covers grows to take in board games, puzzles, magazines, music, movies and video games; then the Shelf name with the line: Everything on your shelf, on your own server">
  </a>
</p>

<p align="center"><em>Scan a barcode, or photograph the whole stack and let AI read the spines. Books, games, music, movies: Shelf keeps track of it all.</em><br>
<a href="https://github.com/dgahagan/shelf/releases/download/v0.182.0/shelf-promo-1080p.mp4">Get the full video</a> (47 seconds, with sound)<br>
<sub>Music: "Clear Air" by Kevin MacLeod (<a href="https://incompetech.com">incompetech.com</a>), licensed under <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a></sub></p>

## Why Shelf?

- **Scan it, and it's in.** Use your phone's camera or any USB or Bluetooth scanner. Shelf works out whether it is a book, a disc or a game, then finds the cover, author, series and description.
- **Add a whole shelf from one photo.** A vision model reads the spines and you approve the list. Use Anthropic, any OpenAI-compatible service, or a local Ollama model.
- **More than books.** Audiobooks, ebooks, comics, manga, magazines, DVDs and Blu-rays, vinyl and CDs down to the exact pressing, video games from Atari to PS5, board games and jigsaw puzzles.
- **Never buy the same thing twice.** Store Mode works without a signal: scan in the shop and see *Owned*, *On wishlist* or *Not in library*.
- **Know who has it, and where it goes.** Lend items with due dates and reminders, track rooms, bookcases and boxes, and audit a shelf by scanning it.
- **Follow your reading and your series.** Reading status, ratings, a journal, a yearly goal, and the volume you need next.
- **One server, several libraries.** Invite your household as owners, members or viewers, and keep a separate library for the kids or a friend.
- **Your data stays yours.** One Docker container and one SQLite file, with no cloud account and no tracking. Lookups send out only what they need, such as a barcode or a title. A photo goes only to the vision service you choose, or nowhere with Ollama. Export everything whenever you like.

**[See all features →](https://github.com/dgahagan/shelf/blob/main/docs/features.md)**

## Quick start

Runs on `linux/amd64` and `linux/arm64` (Raspberry Pi 4/5 on a 64-bit OS). No API keys are needed to start.

Save this as `docker-compose.yml`:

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

Or, without Compose:

```bash
mkdir -p shelf-data
docker run -d \
  --name shelf \
  -p 18888:18888 \
  -v ./shelf-data:/data:z \
  dangahagan/shelf:latest
```

Open **https://localhost:18888** and create your account.

Your browser warns about the certificate the first time. That is expected: Shelf makes its own, because phone cameras only work over HTTPS. Behind a reverse proxy that terminates TLS, set `SHELF_TLS=off`. See [HTTPS & reverse proxy](https://github.com/dgahagan/shelf/blob/main/docs/https-and-reverse-proxy.md).

## A look around

![Browse: a wall of covers with books, games, films, music and puzzles side by side](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/browse.png)

| One photo, a whole stack | Every detail of an item |
|---|---|
| ![Photo Intake: eleven books read from a photo of a stack, ready to approve](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/photo-intake.png) | ![An item page with cover, details, location, value, synopsis and tags](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/detail.png) |

| Your collection in numbers | A picture of your year |
|---|---|
| ![Statistics: totals, a reading goal, and books read per year and month](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/stats.png) | ![Wrap-up image: 12 books read in 2026, with their covers](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/wrapup.png) |

**Made for the phone in your hand, in dark or light:**

![Four phone screens: Browse, Scan, Store Mode saying Owned, and Browse in the light theme](https://raw.githubusercontent.com/dgahagan/shelf/main/screenshots/phones.png)

## Works with what you already run

| | |
|---|---|
| **Reading and audiobooks** | [Hardcover](https://hardcover.app), [Audiobookshelf](https://www.audiobookshelf.org) |
| **Comics, manga and ebooks** | [Komga](https://github.com/dgahagan/shelf/blob/main/docs/komga.md), [Kavita](https://github.com/dgahagan/shelf/blob/main/docs/kavita.md) |
| **Games** | [RomM](https://github.com/dgahagan/shelf/blob/main/docs/romm.md), [IGDB](https://www.igdb.com), [BoardGameGeek](https://boardgamegeek.com) |
| **Films and music** | [TMDb](https://www.themoviedb.org), [MusicBrainz](https://musicbrainz.org), [Discogs](https://www.discogs.com) |
| **Dashboards and scripts** | [Homepage, Homarr and Home Assistant](https://github.com/dgahagan/shelf/blob/main/docs/homelab-integration.md), a documented [API](https://github.com/dgahagan/shelf/blob/main/docs/API.md) |
| **Notifications** | [ntfy or a webhook](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/lending.md) for loans, new volumes and price drops |
| **Sign-in** | [Authelia or Authentik](https://github.com/dgahagan/shelf/blob/main/docs/https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik) through your reverse proxy |

All of these are optional. Book details come from Open Library, Google Books and eight national libraries, with no key needed: [where the data comes from](https://github.com/dgahagan/shelf/blob/main/docs/features.md#metadata-sources).

## Environment variables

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

## Your data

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
                  — libraries saved before a restore
```

Keep both key files out of anything you share. The database itself holds no
key material.

**Backups:** Copy the `data/` directory, or use the built-in backup/restore feature in Settings — with an optional passphrase, backup downloads are AES-encrypted and safe to store off-site. Shelf checks a backup before it replaces anything, and keeps the library it replaces so you can [undo the restore](https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md#undo-a-restore).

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

## Links

- [Documentation](https://github.com/dgahagan/shelf/blob/main/docs/README.md) · [All features](https://github.com/dgahagan/shelf/blob/main/docs/features.md) · [Changelog](https://github.com/dgahagan/shelf/blob/main/CHANGELOG.md)
- [Source code](https://github.com/dgahagan/shelf) · [Issues](https://github.com/dgahagan/shelf/issues) · AGPL-3.0
