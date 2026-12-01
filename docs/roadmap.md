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

If what you actually need is your reverse proxy handling the login (Authelia,
Authentik and friends), **trusted proxy-header auth** is planned too, as its
own piece of work, and is likely to arrive before full OIDC.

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
- **Per-user state.** Each person's own reading status, Hardcover
  account and notifications, instead of one set per library.
- **Sharing between libraries.** Individual items and whole locations
  marked private so they never appear to an outside viewer, borrow requests
  with a lending ledger, wishlists visible for gift-buying with secret claims,
  and "who owns this?" search across the libraries you can see.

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
| [0.100.0](https://github.com/dgahagan/shelf/releases/tag/v0.100.0) | **Crossref fills a magazine's title when the ISSN Portal has none, and the groundwork for households.** A periodical scan now finds the publication through Crossref after a genuine Portal miss. Underneath, every row of your collection now belongs to a library, the first step toward several private libraries on one server; nothing you see changes. From @sudo-rpaisley. |
| [0.99.0](https://github.com/dgahagan/shelf/releases/tag/v0.99.0) | **Creator links on Browse cards, Find this copy, a RomM platform filter, Go to page, and Shelf fully in Simplified Chinese.** A card's creator opens the author filter, each copy has a page showing where it is recorded and what sits beside it, and Ctrl/⌘K jumps to any page in your menu. From @sudo-rpaisley and @litong5969. |
| [0.98.0](https://github.com/dgahagan/shelf/releases/tag/v0.98.0) | **A read-only JSON API for your collection.** Scripts and dashboards can list and filter items (the wishlist is `?owned=0`), read one item with its copies and cover, and list open loans, series gaps and upcoming releases, with an OpenAPI schema to load into Postman or Bruno. Answers @sudo-rpaisley's #224. |
| [0.97.0](https://github.com/dgahagan/shelf/releases/tag/v0.97.0) | **Copy notes, a Keyboard Shortcuts menu entry, and Spanish ISBN lookup.** Each physical copy has its own multiline notes, the account menu opens the shortcut help, and 978-84 / 979-13 ISBNs look up the Biblioteca Nacional de España first. From @sudo-rpaisley and @KoxAlen. Cover images now need a signed-in session, and a share link serves covers only for its own items. |
| [0.96.0](https://github.com/dgahagan/shelf/releases/tag/v0.96.0) | **Scan: Save anyway and + Another copy; the whole interface in Italian.** An unknown barcode can be filed as an Unresolved item, a duplicate scan can add a copy, search finds games and discs by barcode, and the last Italian strings are translated. Shelf also now refuses requests started by other sites, subdomains or ports, and oversized uploads. Contributed by @samuel-hartenstein and @vjandrea. |
---

## Suggesting something

Open a [feature request](https://github.com/dgahagan/shelf/issues/new?template=feature_request.yml).
Requests are read and answered, and the ones that fit get folded into a group
above — several already have. Saying what problem you are trying to solve helps
more than proposing a solution, because the fix that lands is often not the one
first suggested.

This page is not a voting board and requests are not ranked by how many people
ask. Shelf is one person's project, built for a real collection.
