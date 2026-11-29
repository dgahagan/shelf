# Roadmap

What Shelf is likely to grow next, grouped by theme.

**This is direction, not a schedule.** There are no dates and no order here. Items
move, merge and get dropped as the project learns things — a group appearing on
this page is not a commitment that it ships, and its absence is not a refusal.
For what actually shipped, read the [changelog](../CHANGELOG.md).

Some groups say what they wait on. Where that appears it is a technical fact —
the work genuinely reuses something built earlier — not a queue position.

**Status words:** *Planned* means the shape is settled and it is a matter of
building it. *Exploring* means the idea is accepted but the shape is not.

---

## Homelab integration

**Planned.** Shelf should behave like the rest of your stack. The first part shipped in 0.74.0.

- **API tokens and a dashboard document — shipped in 0.74.0.** Read-only
  tokens you make from your account menu, `GET /api/v1/stats`, and tested
  recipes for Homepage and Home Assistant. See
  [Homelab integration](homelab-integration.md).
- **The rest of the read API** — items, loans, wishlist, series and upcoming
  releases under the same tokens, with a published schema. A stable
  read-mostly surface that will not move under you.
- **SSO via OIDC** ([#89](https://github.com/dgahagan/shelf/issues/89)) — sign in
  with the identity provider you already run instead of Shelf keeping its own
  user list. This one builds on the account rework in *Multi-user & households*,
  so it follows that work.

If what you actually need is your reverse proxy handling the login (Authelia,
Authentik and friends), **trusted proxy-header auth** is part of the households
work below and arrives well before full OIDC.

## Multi-user & households

**Planned.** [#48](https://github.com/dgahagan/shelf/issues/48) — the largest
thing on this page, and it will arrive over several releases rather than one.

Today every account shares one library. The goal is that one Shelf install can
host several households — family, friends — each with its own complete library,
and each able to share it with chosen people at chosen access levels. Individual
items and whole locations can be marked private so they never appear to an
outside viewer. On top of that: borrow requests with a lending ledger, wishlists
visible for gift-buying with secret claims, and "who owns this?" search across
the households you can see.

Existing installs upgrade without noticing. Your data becomes the first
household, and nothing visibly changes until you invite someone.

## More sources and languages

**Planned.** Shelf's metadata is good if your books are English and in Open
Library, and thinner otherwise.

- **More national sources.** German ISBNs already route to the Deutsche
  Nationalbibliothek, French ones to the BnF, Italian ones to Italy's national
  network, Dutch ones to
  the Koninklijke Bibliotheek, Hungarian ones to OSZK NEKTÁR and Portuguese
  ones to PORBASE, Polish ones to the Biblioteka Narodowa, and Chinese-language ones to NeoDB. Other
  countries deserve the same.
- **A translated interface.** In progress. It is on by default, and the German,
  Italian and Simplified Chinese catalogs have landed. Each user can pick a
  language or follow the browser; `SHELF_DEFAULT_LANGUAGE` sets the language
  for everyone else. Some text is still English, mostly a few messages and,
  in German and Chinese, the provider cards in Settings. Translating happens
  in the browser on [Weblate](https://hosted.weblate.org/engage/shelf-library/),
  with no git needed. More languages are welcome.

## Reading life

**Planned.** Ratings, did-not-finish and paused states, re-reads, a reading
journal, yearly goals and an Up Next list. This needs per-user state to mean
anything, so it follows the households work.

## Alerts and discovery

**Exploring.**

- **New-release alerts for authors** you follow, beyond the series you watch
  (series watching and the Upcoming releases page shipped in 0.73.0).

---

## Recently shipped

The last five releases that changed something you can see. Some releases change
only security or foundations — 0.50.1 and 0.51.0 hardened sign-in and fixed a
security issue without changing what you see — and those are left out here
rather than listed as "nothing visible". Full detail on every release, visible
or not, is in the [changelog](../CHANGELOG.md).

| Version | What landed |
|---|---|
| [0.92.0](https://github.com/dgahagan/shelf/releases/tag/v0.92.0) | **Board games.** Scan a game's barcode or search BoardGameGeek by title; players, play time, minimum age and box art per printing, categories as tags, Players and Play time filters on Browse, and the title on the local box with the original name kept searchable. From @samuel-hartenstein. The interface can also be translated on Weblate now. |
| [0.91.0](https://github.com/dgahagan/shelf/releases/tag/v0.91.0) | **Italian Settings, and the groundwork for translating in Weblate.** The rest of the Settings Integrations tab and the Komga, RomM and Discogs cards read in Italian. A translation pull request now carries the `.po` only; CI compiles the rest. |
| [0.90.0](https://github.com/dgahagan/shelf/releases/tag/v0.90.0) | **The translated interface is on by default.** Shelf follows each browser's language — German, Italian or Simplified Chinese, else English — and the Account dialog's **Language** field overrides it per user. `SHELF_I18N=off` keeps a whole server in English. |
| [0.89.0](https://github.com/dgahagan/shelf/releases/tag/v0.89.0) | **Move and Shelf Fill say when other copies stayed behind.** Scanning an item's ISBN or UPC moves only its primary copy; when the item has more copies, the card now says how many stayed where they were, and that a copy's own label moves that copy. |
| [0.87.0](https://github.com/dgahagan/shelf/releases/tag/v0.87.0) | **The navigation bar groups its tabs.** Series, Music, Periodicals and Stats sit under **Explore**, Photo Intake and Shelf Fill under **Tools**, so the bar fits at every desktop width in every language Shelf ships. This completes *Choose your features*, which began with the Features page and setup profiles in 0.55.0. |
---

## Suggesting something

Open a [feature request](https://github.com/dgahagan/shelf/issues/new?template=feature_request.yml).
Requests are read and answered, and the ones that fit get folded into a group
above — several already have. Saying what problem you are trying to solve helps
more than proposing a solution, because the fix that lands is often not the one
first suggested.

This page is not a voting board and requests are not ranked by how many people
ask. Shelf is one person's project, built for a real collection.
