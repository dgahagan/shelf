# Configuration

Shelf is configured in two places: **environment variables** for things the
container needs before it starts (port, certificate, secret keys), and the
**Settings page** for everything else. Settings is for server admins and
library owners, and each sees only the cards they can use (see
[The Settings page](#the-settings-page)). You can run Shelf with no
configuration at all. Several libraries on one server need no environment
variable either: see [Libraries & members](user-guide/libraries-and-sharing.md).

## Environment variables

Set these in your `.env` file next to `docker-compose.yml`, or with `-e` on
`docker run`.

| Variable | Default | Purpose |
|---|---|---|
| `CERT_SAN` | `DNS:shelf,DNS:localhost` | Subject Alternative Names for the self-signed certificate. Comma-separated `DNS:<name>` and `IP:<addr>` entries. Add your server's LAN IP and any hostname you'll type in the browser. Checked at every HTTPS start: a change renews Shelf's own certificate on the next restart (then re-install it on devices that trust it). A certificate you supplied yourself is never replaced |
| `SHELF_PORT` | `18888` | Port the app listens on *inside* the container. Usually leave it and change the Compose port mapping instead |
| `SHELF_TLS` | `on` | `on` serves HTTPS with the self-signed certificate in `data/certs/` (generated if absent). `off` serves plain HTTP, for a reverse proxy that terminates TLS itself; existing certificates are left in place. Any other value stops the container at startup. Plain HTTP without a proxy loses the camera scanner and offline Store Mode — see [HTTPS and reverse proxies](https-and-reverse-proxy.md#plain-http-without-a-proxy) |
| `SHELF_TRUST_PROXY` | *(unset)* | The reverse proxy's address as Shelf sees it: comma-separated IPs or CIDRs (e.g. `127.0.0.1`, `172.17.0.1`, `10.0.0.5,127.0.0.1`), or `*`, which is not recommended. Forwarded headers are honoured only from these peers, and `X-Forwarded-For` is read from the right. Unset trusts `127.0.0.1`. Shelf applies this list itself, in the app, so it works the same with or without Docker. In the container, the legacy `1` and any value that is not an address list are ignored with a startup warning, and Shelf then trusts `127.0.0.1` as if unset. Leave unset without a proxy. **Proxy sign-in needs an explicit list of single addresses:** not unset, not `*` and not a network (a `/32` or `/128` is fine). Outside Docker, run uvicorn with `--no-proxy-headers`; it is **required** with proxy sign-in. See [HTTPS and reverse proxies](https-and-reverse-proxy.md#2-reverse-proxy-with-a-real-certificate) |
| `SHELF_TRUSTED_PROXY_AUTH` | *(unset — off)* | `1` (or `on`, `true`, `yes`) lets the reverse proxy sign users in with a header, for Authelia or Authentik. Shelf trusts the header only from an address in `SHELF_TRUST_PROXY`, and only when that list holds single addresses. Any other value leaves it off, with a startup warning. A setting that keeps it off is logged at startup as `Proxy sign-in is OFF: …`. See [Sign-in by your proxy](https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik) |
| `SHELF_PROXY_AUTH_HEADER` | `Remote-User` | The request header that names the user, for proxy sign-in. Unset or empty means `Remote-User` (Authelia's). A name that is not a valid header name, or names a credential, forwarding or request-control header (`Authorization`, `Cookie`, `Host`, `Forwarded`, `Origin`, `X-CSRF-Token`, any `X-Forwarded-*` or `Sec-*`), keeps proxy sign-in off with a startup error |
| `SHELF_PROXY_AUTH_ADMINS` | *(unset — off)* | `1` (or `on`, `true`, `yes`) lets a server admin sign in by the proxy's header. Off, a server admin gets a 403 page through the proxy and signs in directly on Shelf's own port |
| `SHELF_BASE_PATH` | *(unset)* | The URL sub-path Shelf is served under, behind a proxy that strips it — Home Assistant ingress, or several apps on one nginx host (e.g. `/shelf`). Letters, digits and `. _ ~ - /` only; any other value stops the container at startup. The proxy **must strip** the prefix before forwarding. See [Serving under a sub-path](#serving-under-a-sub-path) |
| `SECRET_KEY` | *(auto)* | JWT signing key. If unset, generated at `data/signing.key` (0600) on first start; an existing key from before 0.30 is moved there from the database on the first start after upgrading, so sessions survive. Set it explicitly to run several instances against one database |
| `SHELF_SESSION_DAYS` | `7` | How long a login lasts, in whole days, `1`–`365`. The window slides: a session in use is renewed once it is past half its length, so someone who opens Shelf every few days is never logged out. A value that is not a whole number in range logs a warning at startup and uses 7. Existing sessions keep their old expiry until their next renewal |
| `SHELF_ENCRYPTION_KEY` | *(auto)* | Key for API credentials stored in the database. If unset, generated at `data/encryption.key`. Set it (`openssl rand -hex 32`) so the data directory alone can't decrypt credentials |
| `TZ` | *(unset — UTC)* | The server's time zone, as a name such as `Europe/Berlin`. It decides which day Shelf calls today: when a loan becomes overdue, when 08:00 is for loan messages, and which month an added item counts in on Stats and in a wrap-up. Compose passes only the variables its file names, so `.env` alone is not enough: add `- TZ=Europe/Berlin` under `environment:` in `docker-compose.yml` |
| `DATA_DIR` | `/data` | Where the database, covers and certs live. Only relevant outside Docker |
| `SHELF_I18N` | *(unset — on)* | The translated interface is on: each user's Language choice on the Account page, else the browser's language, else `SHELF_DEFAULT_LANGUAGE`. Text not yet translated shows in English. `off` (or `0`, `false`, `no`) keeps Shelf in English for everyone and hides the picker |
| `SHELF_DEFAULT_LANGUAGE` | *(unset)* | The language for a user who has not picked one and whose browser asks for none Shelf has (`de`, `fr`, `it`, `zh_Hans`). Unset means English. Also the language of the server-wide notification URL, and of notifications to a person who has not picked one: see [Lending → The language of a message](user-guide/lending.md#the-language-of-a-message) |
| `SHELF_DISABLE_RATE_LIMIT` | *(unset)* | Turns off rate limiting — the per-IP limit, the sign-in limit and the per-token limit on `/api/v1`. For tests and local development only |
| `SHELF_DISABLE_PRICE_ALERTS` | *(unset)* | Stops the nightly wishlist price-alert check from starting, so it never calls ISBNdb. For tests only — the test suite sets it; leave it unset in production |
| `SHELF_DISABLE_RELEASE_RADAR` | *(unset)* | Stops the daily release-radar check from starting, so it never calls Hardcover. For tests only — the test suite sets it; leave it unset in production |
| `SHELF_HARDCOVER_URL` | *(unset)* | Overrides the Hardcover GraphQL endpoint. For the test suite only — every E2E server points it at a local stub. Leave it unset in production; Hardcover's own endpoint is used and paced when it is |
| `SHELF_UPC_LOOKUP_URL` | *(unset)* | Overrides the UPC Item DB lookup endpoint. For the test suite only — the E2E gate points it at a local stub. Leave it unset in production; the trial endpoint is used and paced when it is |
| `SHELF_MUSICBRAINZ_URL` | *(unset)* | Overrides the MusicBrainz API root. For the test suite only — every E2E server points it at a local stub. Leave it unset in production; the public service is used and paced when it is |
| `SHELF_TMDB_URL` | *(unset)* | Overrides the TMDb API root. For the test suite only — every E2E server points it at a local stub. Leave it unset in production; the public service is used and paced when it is |
| `SHELF_UPDATE_CHECK_URL` | *(unset)* | Overrides the address the optional update check asks. For the test suite only — every E2E server points it at a local stub. Leave it unset in production; GitHub is asked when it is, and only while the daily check is on or when a server admin presses **Check now** |
| `SHELF_COVERART_URL` | *(unset)* | Overrides the Cover Art Archive root. For the test suite only — every E2E server points it at a local stub. Leave it unset in production; the public service is used when it is |
| `SHELF_ISSN_PORTAL_URL` | *(unset)* | Overrides the ISSN Portal resource URL (a template with an `{issn}` placeholder). For the test suite only — the E2E gate points it at a local stub. Leave it unset in production |
| `SHELF_CROSSREF_JOURNAL_URL` | *(unset)* | Overrides the fixed Crossref journal endpoint (an `{issn}` template) for isolated local tests. Every E2E server points this fallback at a local stub too. Leave it unset in production |

No variable turns the optional update check on or off. A server admin sets it on
the version page: see [Settings → Updates](user-guide/settings.md#updates).

### Serving under a sub-path

Set `SHELF_BASE_PATH` when Shelf is reached at a path such as
`https://home.example/shelf/` rather than at the root of its own host name.
Shelf then puts the prefix on every link, form, script and redirect it sends,
and scopes its session cookie to that path so other apps on the same host
never receive it.

The proxy must **strip** the prefix: Shelf still answers `/browse`, and the
proxy forwards `/shelf/browse` to it as `/browse`. Shelf does not accept the
unstripped form.

Compose passes only the variables its `environment:` list names, so add the
line there as well as to `.env`:

```yaml
    environment:
      - SHELF_BASE_PATH=${SHELF_BASE_PATH:-}
```

nginx — the trailing slash on `proxy_pass` is what strips the prefix. The block
assumes `SHELF_TLS=off`, so Shelf serves plain HTTP to the proxy; against the
built-in HTTPS listener use `https://` and `proxy_ssl_verify off`. See
[HTTPS and reverse proxies](https-and-reverse-proxy.md):

```nginx
location /shelf/ {
    proxy_pass http://127.0.0.1:18888/;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

**Home Assistant ingress** strips its `/api/hassio_ingress/<token>` prefix
itself; an add-on sets `SHELF_BASE_PATH` to that prefix before starting
Shelf. The setting is necessary for ingress but may not be sufficient: Shelf
sends `Content-Security-Policy: frame-ancestors 'none'`, and Home Assistant
shows ingress add-ons inside a frame of its own page. Opening the ingress URL
in its own tab works.

Things to know:

- **Share links** copied under Home Assistant ingress open only for people
  signed in to Home Assistant — that is how ingress controls access.
- **One Shelf per host name.** Store Mode's offline data and queued scans
  live in the browser per *origin*, so two Shelf instances at two prefixes on
  one host name share them. Within one Shelf, the offline data is kept per
  library and per user, and each queued scan remembers the library it was
  made in. Signing out of one instance also removes the other's offline data
  from that browser. Queued scans stay.
- **Do not pick a prefix that is also one of Shelf's own paths** (`/item`,
  `/browse`, `/settings`, `/start`, `/location` …). Shelf leaves a redirect alone when it already
  starts with the prefix, so such a value would break redirects into that area.
- **`/api/v1` clients** behind the same proxy add the prefix to their own
  request paths.

### Credential overrides

Integration credentials are normally entered in Settings and stored encrypted.
Each can instead be supplied as an environment variable, which **takes
priority** over anything stored:

| Variable | Setting |
|---|---|
| `HARDCOVER_TOKEN` | Hardcover **metadata** token (lookups, series, synopses, Discover, release radar). It also acts as the lowest-id server admin's own Hardcover account until they save one on the Account page; every other reader's sync uses the token they saved there, which this never replaces |
| `GOOGLE_BOOKS_API_KEY` | Optional Google Books API key; anonymous lookups remain available when unset |
| `ABS_URL`, `ABS_TOKEN` | Audiobookshelf server URL and the API token for the library sync. `ABS_URL` is also the address each reader's own Audiobookshelf key is used with; `ABS_TOKEN` never replaces that key |
| `ABS_PUBLIC_URL` | Optional browser-facing Audiobookshelf URL, for **Listen** / **Read** links and the edition row's **Open in Audiobookshelf** link only. Set it when `ABS_URL` is an internal Docker or LAN address |
| `ISBNDB_API_KEY` | ISBNdb key (valuation, price alerts) |
| `TMDB_API_KEY` | TMDb credential (DVD / Blu-ray metadata **and** DVD cover search) — either the 32-character v3 API Key or the v4 Read Access Token |
| `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET` | Twitch developer credentials (video game metadata **and** game cover search — both fields are required) |
| `BGG_API_TOKEN` | BoardGameGeek XML API token (board game metadata, box art and the Update from BGG button). BGG issues one per registered application |
| `GAMEUPC_API_KEY` | Optional GameUPC key (board game barcode → BGG id). It decides two things. **Auto** asks GameUPC first on a UPC scan only with a key of your own; without one, Auto never asks GameUPC, so a board game scanned on Auto is not recognized as one. A scan with the media type set to **Board Game** works either way: without a key it uses GameUPC's shared public test endpoint, which serves real data but may be throttled or retired, and a miss there still leaves BGG title search |
| `LIBRARYTHING_TOKEN` | LibraryThing API token, for the English related-edition cover fallback (non-commercial use unless LibraryThing grants permission) |

Useful with Docker secrets or a secrets manager. Vision-provider keys (Photo
Intake) are Settings-only.

A credential supplied this way behaves like a saved one everywhere it matters,
with two differences worth knowing:

- **The Settings field stays blank.** Shelf never echoes a *secret* back into the
  page, whether it came from the database or the environment. Blank does not mean
  unset — leave it blank and the environment value keeps working. (`ABS_URL` and
  `ABS_PUBLIC_URL` are a partial exception: a server URL is not a secret, so
  those fields show the value in use **when one was saved through the form**. A
  value supplied only by the environment still renders the field blank, while
  remaining in force — so if the field is empty but Audiobookshelf links work,
  the variable is what is driving them.)
- **Shelf cannot remove it.** The "Remove saved key" checkbox only deletes the
  stored row, and the environment variable still takes priority afterwards. To
  change or remove an env-supplied credential, change it in your environment and
  restart the container. The checkbox is hidden when the credential comes *only*
  from the environment; if you also saved one through the form earlier you will
  still see it, and clearing that row changes nothing while the variable is set.

**Test key** works against an env-supplied credential — you do not need to paste
a second copy into the form to check it.

White space and line breaks around a value are ignored, so a secret read from a
file may end with one. A line break *inside* a key cannot be sent in a request;
Shelf then says so and does not use the key. (A LibraryThing token is sent in coded form,
as part of an address, and LibraryThing refuses it.) Settings refuses such a key when you
save it, and names the field. It refuses a space inside a key as well, because a
browser turns a pasted line break into a space; only a Hardcover token may begin
with `Bearer `. A key with a space that was saved earlier, or that comes from the
environment, is still used. In Photo Intake, a refused key of a provider that is not
the chosen one is left out, and the rest is saved; Shelf says so.

**`ABS_TOKEN` goes to whichever Audiobookshelf URL is in use.** A token saved in
Settings must be entered again when the URL changes. A token that comes only
from `ABS_TOKEN` does not block the save, because Settings cannot change
it. Shelf sends it to the new URL at the next sync. **Test** still refuses to
send it to a URL that is not the one in use.

**A reader's own Audiobookshelf key is separate.** Each reader saves it on
their Account page, and Shelf sends it only to the address it was saved for.
When the address changes, in Settings or through `ABS_URL`, Shelf stops using
the key and asks that reader for it again. `ABS_TOKEN` never stands in for it.

## The Settings page

**Settings** (in the account menu) has five tabs. This is where each option
lives. Who sees what:

- A **server admin** sees every card marked *server* below. These settings
  apply to every library on the server.
- A library's **owner** sees every card marked *library*. These act on the
  library they are looking at.
- Members and viewers cannot open Settings.
- Settings that belong to one **person** are not in Settings at all. Each
  user sets them on their own [Account page](#account-settings).

A tab shows only when it holds a card you can see. **Users** and **Features**
are server admins only.

A link can open one card. `/settings?tab=NAME` opens a tab, where `NAME` is
`library`, `integrations`, `data`, `users` or `features`. Add `#` and the id
of a field or card to go straight to it: `/settings?tab=integrations#tmdb_api_key`
opens the TMDb key, and `/settings?tab=data#import-export` opens Import /
Export. A tab you cannot see is ignored.

### Library

| Card | Who | Options |
|---|---|---|
| **Collection** | server | Display currency (20 choices; formatting only, never conversion). Preferred language for title searches (its own, shorter list of 16; a book's language is picked from a longer one). Audible marketplace (10 choices, default United States) — used to look up audiobook covers and details by ASIN |
| **Navigation** | server | Which tabs appear in the nav. Tabs for unconfigured integrations hide themselves automatically; you can also hide any tab manually. Hiding a tab here only hides it — its pages keep working. A tab whose feature is turned off under [Features](#features) reads "Turned off in Features" |
| **Locations** | library | Add, rename and delete shelves/rooms. Names must be unique and non-blank — a clash is refused with a message rather than saved. Deleting a location unassigns its items |
| **Borrowers** | library | People you lend to. Deleting a borrower keeps their loan history |
| **Tags** | library | Rename, scope and delete tags. See [Settings → Tags](user-guide/settings.md#tags) |
| **Game Platforms** | server | The platform list used for video games — 30 built in, add your own |
| **Lending** | server | "Overdue after N days" for loans without a due date (0 disables). **Remind before the due date (days)** for loans both ways: 3 at first, 0 turns it off, at most 60. No loan message is sent before 08:00 in the time zone of `TZ`. The server-wide notification URL (ntfy topic or JSON webhook), with a **Send test** button. It gets a library's wishlist price-drop digest, its release-radar digest, its new borrow requests and its overdue loans that no lender's own URL takes — but only for a library a server admin owns or is a member of. It never gets the answer to a borrow request. Owners and members get their libraries' digests at their own URL (Account page). See [Lending → Reminders](user-guide/lending.md#reminders) |
| **Buy links** | server | Your own affiliate tags for the [buy links](user-guide/wishlist-and-store-mode.md#buy-links): `buy_links_bookshop_id` (digits, up to 12), `buy_links_bookshop_host` (`bookshop.org` or `uk.bookshop.org`), `buy_links_amazon_tag` (letters, digits and hyphens, up to 40) and `buy_links_amazon_host` (one of ten Amazon marketplaces, default `www.amazon.com`), and `buy_links_open_library` (`1` adds the untagged Open Library link; anything else is off). A blank tag turns that store off. Not secrets: they are shown as saved |
| **Used price links** | server | The eBay site of the [sold-item links](user-guide/wishlist-and-store-mode.md#used-prices) in Store Mode (`price_links_ebay_host`): `ebay.com`, `ebay.co.uk`, `ebay.de`, `ebay.ca`, `ebay.com.au`, `ebay.fr`, `ebay.it` or `ebay.es`. Blank, the default, is off |
| **Custom links** | server | Up to five links shown on every item page, each a name (up to 40 characters) and an address (up to 500) that can use `{title}`, `{author}`, `{isbn}` and `{barcode}`. One that uses only `{barcode}` is also shown in Store Mode. One that uses `{query}` is shown under a Browse search instead. Stored together as `custom_links`. See [Settings → Custom links](user-guide/settings.md#custom-links) |
| **Public address** | server | The address other devices use to open Shelf (`public_address`). The QR codes on [location labels](user-guide/locations.md#print-a-label-for-a-location) open it, and none print until it is set. It takes `http` or `https`, a host and an optional port, at most 100 characters, such as `https://shelf.example:8443`. A path, query, user name or password is refused: Shelf adds `SHELF_BASE_PATH` itself. Blank turns location labels off. It does not affect share or invite links, which use the address of the browser you copy them in. See [Settings → Public address](user-guide/settings.md#public-address) |
| **Trash** | server | "Prompt to empty Trash after N days" (`trash_retention_days`, default 180; 0 never prompts). Past the window, each library's owners see a dismissable banner linking to the expired rows; nothing is deleted automatically. See [Trash](user-guide/items.md#trash) |

### Integrations

| Card | Who | Options |
|---|---|---|
| **Audiobookshelf Sync** | server | Server URL, optional browser URL, API token, **Test**, per-library include/exclude, per-library destination (the Shelf library each Audiobookshelf library syncs into, shown when the server has more than one), sync interval, manual sync. See [Integrations → Audiobookshelf](user-guide/integrations.md#audiobookshelf) |
| **Hardcover** | server; import and export: library | The metadata token, the reading-status sync schedule (one for everyone), import your Hardcover library, export to Hardcover. Import and export run on the owner's own Hardcover account, connected on their Account page, which also offers them to members; each reader's sync runs on their own. See [Integrations → Hardcover](user-guide/integrations.md#hardcover). Its **Release radar** block sets the series checked per day (`release_radar_cap`, 1–200, default 50) and shows the last run. See [Series → Watching for new volumes](user-guide/series.md#watching-for-new-volumes) |
| **Collection Valuation** | server; **valuate all**: library | ISBNdb API key, valuate all / test key. Its **Price alerts** block sets the drop threshold (`price_alert_threshold_pct`, 1–100, default 15) and books checked per night (`price_alert_nightly_cap`, 1–500, default 100), and shows the last run. See [Price alerts](user-guide/wishlist-and-store-mode.md#price-alerts) |
| **Google Books** | server | Optional API key, **Test Key**. Authenticates the Google Books requests Shelf already makes; keyless access stays enabled without it |
| **Movie Database (TMDb)** | server | API key for DVD / Blu-ray lookups, for **Find cover** on a DVD, and for the lookup a Photo Intake row typed DVD runs when you confirm it |
| **Photo Intake (Vision)** | server | Provider: Anthropic (API key + model), OpenAI-compatible (base URL, optional key, model, image size), or Ollama (URL, model, image size). Image size is the long edge in pixels, a whole number from 256 to 100000; blank means the default, 2048 for OpenAI-compatible and 1024 for Ollama. Only the size of the chosen provider is checked when you save; a wrong size left in the fields of the other one is not stored |
| **BoardGameGeek (Board Games)** | server | BGG XML API token, for board game lookups (barcode scan, title search), **Find cover** on a board game (each printing's box art) and **Update from BGG**; an optional GameUPC key alongside it (see `GAMEUPC_API_KEY` above) |
| **IGDB (Video Games)** | server | Twitch client ID + secret, for game lookups, for **Find cover** on a video game, and for the lookup a Photo Intake row typed Video Game runs when you confirm it |
| **LibraryThing** | server | API token for the English related-edition cover fallback: a book whose own ISBN has no cover gets one from a verified English edition, in **Retry Missing Covers** and as extra **Find cover** tiles. Non-commercial use unless LibraryThing grants permission |
| **Discogs** | server | Personal access token for optional exact-pressing lookup on Music item pages. MusicBrainz remains the canonical release identity; Shelf stores only the selected Discogs Release ID and fetches provider details on demand |

Each card has a short inline setup guide for obtaining its credential. Keys
are **write-only** — once saved you see a masked placeholder and a "clear"
checkbox, never the value. See [Integrations](user-guide/integrations.md).

### Data

| Card | Who | Options |
|---|---|---|
| **Maintenance** | library | Retry missing covers (book-shaped rows only), **Review covers needing attention** (the manual queue, every media type), backfill synopses, fetch missing series from Hardcover (books with an ISBN and no series; needs the Hardcover feature and token), re-run value lookups — the sweeps each with a live progress stream |
| **Import / Export** | library | CSV export; CSV / Goodreads / StoryGraph / LibraryThing / Libib / Audible (audible-cli or Libation) import with "fetch covers" and "to-read → wishlist" options |
| **Sharing** | library | Create and revoke public read-only wishlist / collection links for this library. Not the account menu's **Sharing** page, which manages members and invites |
| **Backup & Restore** | server | Download a database backup (optionally passphrase-encrypted), restore from one |
| **Portable archive** | library | Export the whole library as a zip including physical copies and covers; import with a preview step |

### Users

Server admins only. Add users and choose the library and role each starts in,
mark server admins, reset passwords, delete users, create libraries, and see
every user's API tokens. See [Users & roles](user-guide/users-and-roles.md) and
[Libraries & members](user-guide/libraries-and-sharing.md).

### Features

Server admins only. A switch applies to every library on the server.

Turn optional parts of Shelf on or off: Lending, Series, Statistics, Reading
journal, Store Mode, Gift ideas, Sharing, Valuation, Price alerts, Buy links, Music, Periodicals, Shelf Fill, Photo
Intake, Hardcover, Release radar, Audiobookshelf sync, Komga, Kavita, RomM,
Trip list, Digitization, Collector tools and API tokens. An
upgrade leaves every existing feature as it was. A feature new in a release
starts on, except where an upgrade would switch on something the install's
profile left out: Price alerts, Buy links, Digitization and Collector tools
start off on an upgrade where Valuation is off, Kavita where Komga is off, and Release radar starts off on an upgrade where
Hardcover is off. Reading journal starts off on an upgrade where Statistics is
off. API tokens and Trip list start off on every upgrade: turn API tokens on to use
[Homelab integration](homelab-integration.md), and Trip list for its
[page](user-guide/trip-list.md). Release radar also needs
Hardcover on to do anything. A new
install starts with the profile chosen in the
setup wizard. **Help me choose**, below, can suggest a better fit afterwards.
Scanning, Browse, items, locations, tags, Trash, settings, users, backups and
logs are core and cannot be turned off.
Buy links can be on and still show nothing: no link appears until a tag is
saved, or the Open Library box is ticked, under Library → **Buy links**.
**Gift ideas** is in the Standard profile and starts on, also on an upgrade.
It does nothing until a library owner ticks **Can see gift ideas** for a
viewer on the **Sharing** page. Only those viewers ever see its page; for
everyone else `/gifts` is *not found*, whether the feature is on or off. See
[Wishlist & Store Mode → Gift ideas](user-guide/wishlist-and-store-mode.md#gift-ideas).

**Profiles.** A profile is a starting set of features:

| Profile | Features on |
|---|---|
| **Minimal** | None — only the core above |
| **Standard** | Lending, Series, Statistics, Reading journal, Store Mode, Gift ideas, Music, Periodicals, Shelf Fill |
| **Everything** | Standard, plus Sharing, Valuation, Price alerts, Buy links, Photo Intake, Hardcover, Release radar, Audiobookshelf sync, Komga, Kavita, RomM, Trip list, Digitization, Collector tools and API tokens |

The **Profiles** row at the top of Features applies one in a single step and
shows which one the install matches. After you turn one feature on or off by
hand, it may match none and reads **Custom**. A profile is not stored: it is
only a way to set the switches below it. Each profile lists what applying it
would turn on and turn off from where the install is now. Applying one asks
first when it would turn off Lending, or Sharing while there are share links,
as the individual switches do. It does not ask before turning off an
integration you have set up, such as Hardcover or Audiobookshelf sync — check
its **Turns off** line first.

**Help me choose.** The link beside the profiles opens a guide at
`/settings/guide`. Home links to it too, for a server admin whose library is
empty. Only a server admin can open it. It asks what you own, what you want to
do and how much you want to see. **Show me** then lists every feature, ticked
or clear, with the reason and what it needs: **Works now**, **Free to set
up**, **Needs your own server** or **May cost money**. **Now on** and **Now
off** mark the boxes that differ from the switches in use. Below the features
it lists optional keys that suit what you own, such as TMDb for DVDs, if they
are not saved yet.

Change any box you like. Nothing changes until **Save these features**, which
sets the same switches as the rows below, for every library on the server.
It asks nothing more first. Instead, when Sharing or Lending would go off, the
preview says beside the clear box what would stop. To undo a save, apply a
profile or change the switches.

The preview also has the box for the optional
[update check](user-guide/settings.md#updates), as it is set now. It is not a
feature: it belongs to the server, no answer ticks it, and the count of switches
that would change leaves it out. A profile does not change it either. To turn it
off again, clear the box here or on the version page.

The guide opens with the boxes that match the switches in use, as closely as
its questions allow. Some answers cover more than one feature. If only some of
those are on, such as Price alerts without Buy links, the preview can suggest
turning them off, so look for **Now on** beside a clear box before you save.

Shelf saves only the switches and that box. Your answers are in the page address, so your
browser history and the server's logs can keep them.

A feature that is off:

- **hides its tab** from the nav,
- **refuses its pages and actions** — a page says the feature is turned off
  (a server admin gets a **Turn on** button there),
- **disappears from the pages that stay on** — the item page, Home, Browse,
  Scan and Stats drop its buttons, badges, links and read-outs. Fields you
  typed onto an item stay, such as a series name or a manual value,
- **pauses its background job** — Audiobookshelf sync, Hardcover sync, the
  overdue-loan digest, the nightly price-alert check and the daily
  release-radar check skip their runs until it is back on,
- **keeps all its data.** Turning it back on shows everything again,
  including anything added while it was off.

This is stronger than hiding a tab under **Navigation**, which only takes the
tab out of the nav bar. An integration's own card under **Integrations** stays
usable while its feature is off, so you can set it up and test the connection
before you turn it on. Until it is set up, its row here says what it still
needs, such as a free Hardcover token, and a **Set it up** button opens the
right field. Valuation is the exception: its row does not check for a key.
While the feature is off, the card under **Integrations** says so, links back
here, and keeps only its setup controls: sync, import, export and run buttons go until
the feature is back on.

**Digitization** covers the **Digitization** section on the page of a disc or
tape, the action in Browse's bulk bar and the Browse filter. With the feature
off, a bookmark or saved search that uses the filter still works. See
[Items → Digitization](user-guide/items.md#digitization).

**Trip list** covers the [Trip list](user-guide/trip-list.md) page, for owners and
members. Turning it off keeps the packing list for when it is back on.

**Collector tools** covers copy labels, the **Audits** pages and the
**Duplicates** page (owners only). Location labels are not part of it. The audit
strip on Scan → Inventory is not part of it: with Collector tools off you can
still start an audit, scan into it and finish it, and its scans are kept; only
reading the report waits until the feature is on. See [Audits](user-guide/audits.md).

Two features ask before a switch or a profile turns them off, because the
change reaches other people: **Sharing** says how many share links will stop working, and
**Lending** says that overdue reminders pause in every library. Sharing asks only
when there is a link to lose. Lending always asks, because another library can have
loans; the number of open loans it names is this library's.

## Account settings

Every user (any role) has an **Account page** — account menu → **Account** —
not part of Settings. A [reader](user-guide/users-and-roles.md#readers) has
no sign-in and so no Account page; a guardian reading as one still sees
their own. On it they change their own display name, language,
password and the page the installed app opens on, and manage their own API
tokens. Three settings there are personal
credentials, stored encrypted and shown write-only, like the keys in
Settings:

| Setting | Who | What it does |
|---|---|---|
| **Hardcover** token | every role | The reader's own Hardcover account. Their reading-status sync, **Push to Hardcover**, and Hardcover import and export run on it. See [Integrations → Hardcover](user-guide/integrations.md#hardcover) |
| **Audiobookshelf** API key | every role, once the server has an Audiobookshelf address | The reader's own Audiobookshelf account. Shelf reads the books they finished from it, when they ask. See [Integrations → Import your finished books](user-guide/integrations.md#import-your-finished-books) |
| **Notifications** URL and format | owners and members of any library | An ntfy topic or JSON webhook for the overdue reminders of the loans they make, for the price-drop and release-radar digests and new borrow requests of every library they own or are a member of, and for the answer to each borrow request they make. See [Lending → Reminders](user-guide/lending.md#reminders) |

See [Users & roles → The Account page](user-guide/users-and-roles.md#the-account-page).

## Where things are *not* configurable

- Metadata source order (a national bibliography where one covers the ISBN —
  DNB for German ISBNs, BnF for French ones, SBN for Italian ones, KB for Dutch
  ones, BN for Polish ones, NeoDB for Chinese-language ones → Open Library →
  Hardcover → Google Books) is fixed; see [Architecture](architecture.md). National
  routing follows the ISBN's registration group and has no on/off switch, for
  SBN, DNB, BnF, KB, BN or NeoDB.
- Outbound API pacing per host is fixed to each provider's published limit.
- The Audible catalogue (Audnexus) has no on/off switch. It is called only
  for an audiobook with an ASIN that has no cover, from the cover picker for
  such an audiobook, or when you press **Fill details from Audible**.
- Media types are a fixed list: book, audiobook, eBook, magazine,
  DVD / Blu-ray, vinyl, cassette, CD, digital music, comic / graphic novel,
  Manga, video game, board game, jigsaw puzzle. A kids' book is a **book carrying a `Kids` tag**, not a
  media type of its own — see [Items → Tags](user-guide/items.md).
  `kids_book` is still accepted on *input* (a CSV, an archive, or a device
  whose cached form still offers it) and is stored as `book`; from a CSV or
  an archive it also adds the `Kids` tag. The scan tab's **Auto** is a choice about how to scan,
  not a stored media type — it is never stored on an item; see
  [Scanning → Media types](user-guide/scanning.md#media-types).
