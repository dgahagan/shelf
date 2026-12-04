# Roadmap

What Shelf is likely to grow next, grouped by theme.

**This is direction, not a schedule.** There are no dates and no order here. Items
move, merge and get dropped as the project learns things — a group appearing on
this page is not a commitment that it ships, and its absence is not a refusal.
For what actually shipped, read the [changelog](../CHANGELOG.md).

Some groups say what they wait on. Where that appears it is a technical fact —
the work genuinely reuses something built earlier — not a queue position.

**Status words:** *In progress* means part of the group has shipped and the
rest is being built. *Planned* means the shape is settled and it is a matter of
building it. *Exploring* means the idea is accepted but the shape is not.

---

## Homelab integration

**Planned.** Shelf should behave like the rest of your stack. Tokens shipped in 0.74.0 and the read API in 0.98.0; single sign-on is what remains.

- **API tokens and a dashboard document — shipped in 0.74.0.** Read-only
  tokens you make from your account menu, `GET /api/v1/stats`, and tested
  recipes for Homepage and Home Assistant. See
  [Homelab integration](homelab-integration.md).
- **The rest of the read API — shipped in 0.98.0.** Items, loans, the
  wishlist, series and upcoming releases under the same tokens, with a
  published schema and a promise that v1 only grows. See [API](API.md).
- **SSO via OIDC** ([#89](https://github.com/dgahagan/shelf/issues/89)) — sign in
  with the identity provider you already run instead of Shelf keeping its own
  user list. This one builds on the account rework in *Multi-user & households*,
  so it follows that work.

- **Sign-in by your reverse proxy — shipped in 0.106.0.** If your proxy
  already handles the login (Authelia, Authentik and friends), Shelf can sign
  people in from the header it sends. See
  [HTTPS and reverse proxies](https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik).

## Multi-user & households

**In progress.** [#48](https://github.com/dgahagan/shelf/issues/48) — the
largest thing on this page, arriving over several releases rather than one.

The goal is that one Shelf install can host several households — family,
friends — each with its own complete library, and each able to share it with
chosen people at chosen access levels.

- **Several libraries, invites and per-library roles — shipped.** A server
  admin creates libraries; an owner invites people by single-use link as an
  owner, member or viewer; everyone switches between the libraries they
  belong to. See [Libraries & members](user-guide/libraries-and-sharing.md).
  Existing installs upgrade without noticing: your data is the first library,
  and nothing visibly changes until you invite someone.
- **Per-user state — shipped.** Each person keeps their own reading status,
  Hardcover account and notifications, instead of one set per library; and
  each Audiobookshelf library syncs into the one library you choose.
- **Sharing between libraries — partly shipped in 0.106.0.** Items marked
  private so a library's viewers never see them, search across all your
  libraries with an "Also in …" note when you scan, and borrow requests with a
  Borrowing page listing your requests and loans in every library. Each
  library's notifications now go to its own people. See
  [Lending → Borrow requests](user-guide/lending.md#borrow-requests).
- **Still to come.** Whole locations marked private, and wishlists visible
  for gift-buying with secret claims.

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

**In progress.** Ratings are in: each member gives their own half-star
rating, and imports from Goodreads, StoryGraph, LibraryThing and Hardcover
fill a missing one. Still planned: did-not-finish and paused states,
re-reads, a reading journal, yearly goals and an Up Next list.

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
| [0.106.0](https://github.com/dgahagan/shelf/releases/tag/v0.106.0) | **Ask to borrow from another library, search all your libraries, rate what you read, and hide an item from viewers.** Each library's notifications now go to its own people, sign-in can come from your reverse proxy, Trash restores many items at once, and archives keep your location tree. A label-sheet fix from @sudo-rpaisley. |
| [0.105.0](https://github.com/dgahagan/shelf/releases/tag/v0.105.0) | **Change label stock and starting position on the printable sheet**, plus three corrections: Cover Review counts items with a blank cover path, a bulk update reports how many items it actually changed, and Upcoming hides Series controls when Series is off. All four from @sudo-rpaisley. |
| [0.104.0](https://github.com/dgahagan/shelf/releases/tag/v0.104.0) | **One Shelf library per Audiobookshelf library.** On a server with several libraries, each Audiobookshelf library now syncs into the one a server admin picks, rather than into all of them, and cross-format links never join two libraries. A server with one library sees no change. |
| [0.103.0](https://github.com/dgahagan/shelf/releases/tag/v0.103.0) | **Your own reading status, Hardcover account and notifications; filter Browse by several media types.** Each member of a library keeps their own status, dates and reading history, connects their own Hardcover account, and gets loan reminders at their own address on the new Account page. Browse filters by several media types at once, from @sudo-rpaisley. |
| [0.102.0](https://github.com/dgahagan/shelf/releases/tag/v0.102.0) | **More than one library on a server, invite links, and a library switcher.** A server admin creates a library and hands its owner a one-time invite link; owners invite members and viewers from the new Sharing page, and anyone in two libraries switches between them from the account menu. Roles now belong to each library, with running the server split out as a server-admin flag. |
---

## Suggesting something

Open a [feature request](https://github.com/dgahagan/shelf/issues/new?template=feature_request.yml).
Requests are read and answered, and the ones that fit get folded into a group
above — several already have. Saying what problem you are trying to solve helps
more than proposing a solution, because the fix that lands is often not the one
first suggested.

This page is not a voting board and requests are not ranked by how many people
ask. Shelf is one person's project, built for a real collection.
