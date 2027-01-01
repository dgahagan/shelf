# Shelf

[![Release](https://img.shields.io/github/v/release/dgahagan/shelf)](https://github.com/dgahagan/shelf/releases)
[![Docker Pulls](https://img.shields.io/docker/pulls/dangahagan/shelf)](https://hub.docker.com/r/dangahagan/shelf)
[![CI](https://github.com/dgahagan/shelf/actions/workflows/test.yml/badge.svg)](https://github.com/dgahagan/shelf/actions/workflows/test.yml)
[![Unit tests](https://img.shields.io/badge/unit%20tests-32022%20passing-brightgreen)](https://github.com/dgahagan/shelf/actions/workflows/test.yml)
[![E2E tests](https://img.shields.io/badge/e2e%20tests-2885%20passing-brightgreen)](https://github.com/dgahagan/shelf/actions/workflows/test.yml)
[![License: AGPL-3.0](https://img.shields.io/github/license/dgahagan/shelf)](LICENSE)
[![Translation status](https://hosted.weblate.org/widget/shelf-library/svg-badge.svg)](https://hosted.weblate.org/engage/shelf-library/)

**Everything on your shelf, on your own server.** Shelf is a self-hosted catalog for the things you own: books, comics, music, films, video games, board games and puzzles. Scan a barcode, or photograph a whole shelf, and it fills in the title, the cover and the details.

<p align="center">
  <a href="https://github.com/dgahagan/shelf/releases/download/v0.182.0/shelf-promo-1080p.mp4">
    <img src="screenshots/promo.webp" width="800" alt="Shelf promo — a barcode is scanned and the book is added; one photo of a stack of 11 books becomes a list to approve, read from the spines by AI; a wall of covers grows to take in board games, puzzles, magazines, music, movies and video games; then the Shelf name with the line: Everything on your shelf, on your own server">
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

**[See all features →](docs/features.md)**

## Quick start

You need Docker with Compose, on an x86-64 or ARM64 machine (a Raspberry Pi 4 or 5 is fine). No API keys are needed to start.

1. Make a folder and save this in it as `docker-compose.yml`:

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

2. Start it:

   ```bash
   docker compose up -d
   ```

3. Open **https://localhost:18888**, or `https://<server-ip>:18888` from another device, and create your account.

Your browser warns about the certificate the first time. That is expected: Shelf makes its own, because phone cameras only work over HTTPS. [HTTPS & reverse proxy](docs/https-and-reverse-proxy.md) shows how to get rid of the warning.

Next: **[Getting started](docs/user-guide/getting-started.md)** · [Installation in detail](docs/installation.md) · [Configuration](docs/configuration.md) · [Moving from Goodreads, StoryGraph, LibraryThing or Libib](docs/user-guide/import-and-export.md#reading-trackers-and-catalogue-apps)

## A look around

![Browse: a wall of covers with books, games, films, music and puzzles side by side](screenshots/browse.png)

| One photo, a whole stack | Every detail of an item |
|---|---|
| ![Photo Intake: eleven books read from a photo of a stack, ready to approve](screenshots/photo-intake.png) | ![An item page with cover, details, location, value, synopsis and tags](screenshots/detail.png) |

| Your collection in numbers | A picture of your year |
|---|---|
| ![Statistics: totals, a reading goal, and books read per year and month](screenshots/stats.png) | ![Wrap-up image: 12 books read in 2026, with their covers](screenshots/wrapup.png) |

**Made for the phone in your hand, in dark or light:**

![Four phone screens: Browse, Scan, Store Mode saying Owned, and Browse in the light theme](screenshots/phones.png)

## Works with what you already run

| | |
|---|---|
| **Reading and audiobooks** | [Hardcover](https://hardcover.app), [Audiobookshelf](https://www.audiobookshelf.org) |
| **Comics, manga and ebooks** | [Komga](docs/komga.md), [Kavita](docs/kavita.md) |
| **Games** | [RomM](docs/romm.md), [IGDB](https://www.igdb.com), [BoardGameGeek](https://boardgamegeek.com) |
| **Films and music** | [TMDb](https://www.themoviedb.org), [MusicBrainz](https://musicbrainz.org), [Discogs](https://www.discogs.com) |
| **Dashboards and scripts** | [Homepage, Homarr and Home Assistant](docs/homelab-integration.md), a documented [API](docs/API.md) |
| **Notifications** | [ntfy or a webhook](docs/user-guide/lending.md) for loans, new volumes and price drops |
| **Sign-in** | [Authelia or Authentik](docs/https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik) through your reverse proxy |

All of these are optional. Book details come from Open Library, Google Books and eight national libraries, with no key needed: [where the data comes from](docs/features.md#metadata-sources).

## Documentation

- **Set up:** [Installation](docs/installation.md) · [Configuration](docs/configuration.md) · [HTTPS & reverse proxy](docs/https-and-reverse-proxy.md) · [Upgrading & backups](docs/upgrading-and-backups.md)
- **Use it:** [Getting started](docs/user-guide/getting-started.md) · [Scanning](docs/user-guide/scanning.md) · [Photo Intake](docs/user-guide/photo-intake.md) · [Browse & search](docs/user-guide/browse-and-search.md) · [Lending](docs/user-guide/lending.md) · [Wishlist & Store Mode](docs/user-guide/wishlist-and-store-mode.md) · [every guide](docs/README.md)
- **Get help:** [FAQ](docs/faq.md) · [Troubleshooting](docs/troubleshooting.md) · [Open an issue](https://github.com/dgahagan/shelf/issues)
- **Follow along:** [Roadmap](docs/roadmap.md) · [Changelog](CHANGELOG.md)

## Contributing

Bug reports and ideas are welcome, and so are pull requests: start with [CONTRIBUTING.md](CONTRIBUTING.md) and the [development guide](docs/development.md). Shelf is built with Python (FastAPI), SQLite, HTMX, Alpine.js and Tailwind CSS.

The interface comes in English, French, German, Italian and Simplified Chinese. You can [help translate it on Weblate](https://hosted.weblate.org/engage/shelf-library/) without writing any code. Thank you to all the [translators](TRANSLATORS.md).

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
