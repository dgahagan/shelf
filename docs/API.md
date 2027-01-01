# The `/api/v1` API

Shelf has a small JSON API for apps, scripts and dashboards. It lists
and reads items, open loans, series and upcoming releases. Everything under
`/api/v1/` is a versioned contract. No other `/api/` route is: those serve
the web UI and can change in any release.

## Authentication

Send an **API token** in the `Authorization` header:

```bash
curl -k -H "Authorization: Bearer shelf_…" https://shelf.lan:18888/api/v1/items
```

[Homelab integration → API tokens](homelab-integration.md#api-tokens) says how
to turn the feature on and make a token. A token works under `/api/v1/` only.
It reads only, with the **viewer** role, unless you tick **Allow changes** when
you make it; see [Writing: scan](#writing-scan-lend-return).
A token reads **one library**: the one its owner was looking at when they
made it. Switching libraries in the browser does not change what a token
reads, and a token stops working if its owner leaves that library. To read
two libraries, make a token in each. Reading status and its dates are each
person's own, so a token reads its owner's.
**A token never reads an item marked
[private](user-guide/users-and-roles.md#private-items)**, whoever made it: an
owner's token reads what a viewer reads.
A signed-in browser can also open any `/api/v1/` address with its session; it
reads the library that browser is looking at, with that person's role there. To
write, it must also send Shelf's `X-CSRF-Token` header. A token needs none.
An owner's or member's session therefore sees private items. The API has no
field that marks an item private.

**Call the API from a program, not from a web page of another site.** Shelf
answers `403` to a call, also a `GET` with a good token, that has an `Origin`
header for another address or a `Sec-Fetch-Site` header other than `same-origin`
or `none`. Browsers send these by themselves, and so does an app that makes its
calls from a web view. Such an app must use its platform's own HTTP client.

`-k` accepts Shelf's self-signed certificate. See
[Self-signed certificates](homelab-integration.md#self-signed-certificates).

If Shelf runs under a sub-path (`SHELF_BASE_PATH`), every address below
starts with that path, and so does every `cover_url` Shelf returns.

## Routes

Every route below answers `GET` and `HEAD`, and sends `Cache-Control: no-store`.
The routes that write are under [Writing: scan](#writing-scan-lend-return).

| route | returns | needs the feature |
|---|---|---|
| `GET /api/v1/stats` | Counts for dashboards (see [Homelab integration](homelab-integration.md#get-apiv1stats)) | API tokens |
| `GET /api/v1/items` | A page of items, filtered and sorted | API tokens |
| `GET /api/v1/items/{id}` | One item, with its copies | API tokens |
| `GET /api/v1/items/{id}/cover` | The item's cover image | API tokens |
| `GET /api/v1/loans` | Open loans | API tokens, Lending |
| `GET /api/v1/series` | Series, with their gaps | API tokens, Series |
| `GET /api/v1/upcoming` | The first 500 rows of the Upcoming page's list | API tokens, Release radar, Hardcover |
| `GET /api/v1/openapi.json` | The OpenAPI schema for all of the above | API tokens |

Items in Trash never appear. An item in Trash answers `404` by id. A private
item does the same for a token or a viewer's session: it is missing from every
list and count, and answers `404` by id, cover included.

**The [reading journal](user-guide/journal.md) is not in the API**, not even
the token owner's own entries. A token is made to hand to an app, a
dashboard or a script, and private notes do not belong in that channel. No
route and no item field carries a journal entry or a progress value.

## Listing items

`GET /api/v1/items` takes every filter the Browse page has, as query
parameters with the same names, plus `sort`, `page` and `per_page`.

| parameter | meaning |
|---|---|
| `q` | Text search. Matches the text as typed in title, authors, ISBN, UPC, ASIN, narrator or original title, or every main word of it in any order in title, subtitle, authors, original title, series or narrator. Small words such as "the" and "and" are optional; which ones follows the request's `Accept-Language` header, or else the server's default language. The contents of a magazine are not searched |
| `media_type_filter` | One stored media type: `book`, `dvd`, `video_game`, `cd`, `board_game`, … |
| `media_types_filter` | Strict CSV of distinct canonical media IDs, e.g. `book,dvd`. Matches any selected type, intersected with other filters; cannot combine with a nonempty `media_type_filter` |
| `source_filter` | Where the record came from, as a stored value — the same values Browse's Source filter offers |
| `location_filter` | A location id, or `none` for items with no location |
| `include_sublocations` | `1` also matches the places below `location_filter`. Any other value is ignored, and without a location id it changes nothing |
| `reading_status` | `want_to_read`, `reading`, `paused`, `dnf` or `read` (the same five for watched and played media), as the token's owner set it. Or `unread`, which is no stored status: it finds items with no status and items marked `want_to_read`, but no music and no magazines |
| `rating` | The token owner's own rating: `1` to `5` for at least that many stars, or `none` for unrated |
| `owned` | `1` owned, `0` the wishlist, `none` neither |
| `lent_out` | `1` for items lent out now |
| `borrowed` | `1` for items the library has [borrowed](user-guide/lending.md#what-you-borrowed) from somebody else now. Any other value is ignored |
| `tag` | One tag name |
| `author_filter` | One author id |
| `language` | A language code: usually two letters (`ja`), or a code with its script (`zh-Hant`, `zh-Hans`). It also finds other stored spellings of the same language: `ga` finds `gle`, and `gle` finds `ga`. A code Shelf does not know is matched exactly |
| `players` | Board games for this many players (`10` means 10 or more) |
| `play_time` | Board games by length: `short`, `medium`, `long`, `epic` |
| `pieces` | Jigsaw puzzles by piece count: `small` (under 500), `medium` (500–999), `large` (1,000–1,999), `huge` (2,000 or more) |
| `disc_format` | Films on this disc: `dvd`, `bluray` or `uhd`, or `none` for films with no format recorded. A combo pack is found under each of its formats |
| `digitization` | Owned DVDs, CDs, vinyl and cassettes in one [digitization state](user-guide/items.md#digitization): `todo` (not digitized), `done`, `verified` or `skipped`. It works with the Digitization feature off too |
| `romm_platform` | Items with a RomM attachment saved under this RomM platform id |
| `sort` | `newest` (default), `best` (closest to `q` first; without a `q`, newest first), `oldest`, `title_asc`, `title_desc`, `author`, `year_desc`, `year_asc`, `rating` (the token owner's rating, highest first, unrated last), `series` (series name, then volume; items without a number last in their series, items without a series at the end) |
| `page` | Page number, from `1` (default `1`) |
| `per_page` | Items a page, `1` to `200` (default `60`) |

The schema at `/api/v1/openapi.json` lists the same parameters, taken from the
same source, so it is always current.

**The wishlist is `GET /api/v1/items?owned=0`.** There is no separate wishlist
route.

**A parameter Shelf does not know is an error, not ignored.** An unknown name,
a name given twice, a `sort` that is not in the list, or a `page` or
`per_page` out of range answers `422`:

```json
{"error": "invalid_parameter", "parameter": "colour", "ok": false,
 "message": "Unknown parameter: colour"}
```

So a script written for a later Shelf, with a filter this one lacks, gets an
error instead of a list wider than it asked for. A filter *value* that matches
nothing (`location_filter=999`) is not an error: it gives an empty list.

`media_types_filter` is deliberately stricter: unknown IDs (including retired
aliases), whitespace, empty entries, duplicates, explicit empty CSV or mixing
single/multiple type selections answer 422. Omit it for all types. The input is
bounded to 512 characters and at most one of each configured media type. v1
still rejects every repeated parameter, including this one; use one CSV value,
not the repeated keys used by a native HTML multiple-select form. Existing
`media_type_filter=book` links and clients are unchanged.

**Pagination.** The response carries the page and the total:

```json
{
  "items": [ … ],
  "total": 1240,
  "page": 2,
  "per_page": 60,
  "has_more": true
}
```

Ask for the next page while `has_more` is `true`. A page past the end answers
`200` with an empty `items` list. Every sort ends on the item id, so items
that tie (two added in the same second) keep one order from page to page.

### The item fields

| field | meaning |
|---|---|
| `id` | The item id |
| `title`, `subtitle`, `authors` | As on the item page. `authors` is one string |
| `media_type` | The stored media type |
| `isbn`, `isbn10`, `upc`, `asin` | Identifiers, or `null` |
| `publisher`, `publish_year`, `language` | Or `null`. `publish_year` is a whole year. `language` is the stored code: usually two letters, with a script for `zh-Hant` and `zh-Hans` |
| `series_name`, `series_position`, `series_label` | `series_position` is a number for sorting; `series_label` is the text shown, when it differs. For an omnibus the position is its first volume and the label lists them all: `8` and `"8, 15, 19"` |
| `owned`, `wishlisted` | `true` or `false` |
| `borrowed` | `{"from": "City library", "since": "2027-01-04", "due_date": "2027-01-25", "overdue": false}` while the library has the item from somebody else, or `null`. `from` is `null` when nobody noted a name, `due_date` when there is no date |
| `reading_status` | The token owner's own status, or `null` when they have set none. Each member of a library has their own |
| `rating` | The token owner's own rating in half-stars, `1` to `10` (`7` is 3½ stars), or `null` when they have not rated it. Each member of a library has their own |
| `location` | `{"id": 3, "name": "Shelf A"}`, or `null` |
| `tags` | Tag names |
| `cover_url` | Where to read the cover, or `null` if the item has none |
| `created_at`, `updated_at` | Timestamps as stored |
| `value` | `{"estimated", "manual", "effective", "currency", "updated_at"}`, or `null` |

**`value` is `null` when Valuation is off, and is never missing.** When it is
on, `effective` is the manual value if one is set, else the estimate — the
same rule as the Stats page.

**`borrowed` is `null` when Lending is off**, and is never missing. It is the other
direction of `GET /api/v1/loans`, which lists only what the library lent out.

`GET /api/v1/items/{id}` adds `description`, `page_count`, `narrator`,
`duration_mins`, `platform`, `original_title`, `min_players`, `max_players`,
`min_age`, `piece_count`, `date_started`, `date_finished` (the token owner's own, like
`reading_status`), `digitization`, `digitization_note`, `disc_formats`, and
`copies`: each copy's `id`,
`copy_number`, `location`, `condition` and `is_primary`, in copy-number order.

`disc_formats` is a list drawn from `dvd`, `bluray` and `uhd`, in that order: a
4K combo pack is `["bluray", "uhd"]`. It is empty when no format is recorded,
and for every item that is not a `dvd`.

`digitization` is `done`, `verified` or `skipped`, or `null` when the item is
not digitized. `digitization_note` is its note, or `null`. An item can have a
note and no state. Both are `null` when the Digitization feature is off, and for
every item that is not an owned DVD, CD, vinyl record or cassette.

An item's or a copy's **Notes**, sync record ids, copy provenance and
acquisition prices are not part of the API.

A number field whose stored value is not a number (an import can leave text
there) is `null`, never an error.

### Covers

`cover_url` is `/api/v1/items/{id}/cover`. Read it with the same token. Each
cover fetch counts as one request against the token's limit (60 a minute), so
a script that saves every cover in a large library should pace itself.

## Loans, series, upcoming

- `GET /api/v1/loans` → `{"loans": [...], "total": N}`. Each loan has `id`,
  `item_id`, `item_title`, `borrower`, `checked_out`, `due_date` and
  `overdue`. Oldest loan first. `overdue` uses the same rule as the overdue
  count in `/api/v1/stats`.
- `GET /api/v1/series` → `{"series": [...], "total": N}`. Each series has
  `name`, `media_types`, `item_count`, `owned_count`, `wishlist_count`,
  `owned_positions`, `gaps` (whole-number positions you do not have, up to the
  highest you do), `complete` (from a Hardcover check, or `null`), and
  `items`. Largest series first.
  An omnibus gives several positions: with `8, 15, 19` as its series number,
  `owned_positions` holds 8, 15 and 19, and `gaps` holds none of them. So
  `owned_positions` can be longer than `owned_count`, which counts items. In
  `items`, `position` is the first number (8) and `label` the text as typed
  (`"8, 15, 19"`). `label` is `null` when it says no more than the number.
- `GET /api/v1/upcoming` → `{"upcoming": [...], "total": N}`. Each row has
  `id`, `title`, `authors`, `series_name`, `series_position`, `release_date`
  and `cover_url` (Hardcover's own image address). The rows are in the
  Upcoming page's order. At most the first 500 are returned, and `total`
  counts all of them. There is no parameter for the rest.

## Writing: scan, lend, return

A token is read-only unless you tick **Allow changes** when you make it. A write
token acts as its owner, capped at member, and only while the owner may edit
that library. It never gets server administration.

| route | body | does |
|---|---|---|
| `POST /api/v1/scan` | `{"code", "mode", "media_type", "location_id", "borrower_id"}`; only `code` is required | What a scan on the Scan page does. `mode`: `add` (default), `wishlist`, `move`, `lookup`, `lend`, `return`. `media_type`: `auto` (default) or a type such as `book` or `dvd` |
| `POST /api/v1/items/{id}/lend` | `{"borrower_id"}` | Lends the item |
| `POST /api/v1/items/{id}/return` | none | Checks it back in |
| `GET /api/v1/borrowers` | | Borrowers, for the lend picker. A read-only token gets `403` |
| `GET /api/v1/locations` | | Locations, for the scan picker |
| `GET /api/v1/token` | | `{"can_write"}`: may this token make changes? |

The body is JSON and needs the header `Content-Type: application/json`; without
it the answer is `422`. Look up a book:

```bash
curl -k -X POST https://shelf.lan:18888/api/v1/scan \
  -H "Authorization: Bearer shelf_…" \
  -H "Content-Type: application/json" \
  -d '{"code": "9780441172719", "mode": "lookup"}'
```

```json
{"ok": true, "status": "found", "message": "Location: Shelf A", "item_id": 12,
 "title": "Dune", "authors": "Frank Herbert", "owned": true}
```

A loan made here has no due date.

Scan, lend and return answer
`{"ok", "status", "message", "item_id", "title", "authors", "owned"}`,
with HTTP `200` whatever the outcome. `ok` says whether the scan found or did
what was asked. `status` is one of these, and `ok` follows from it. New statuses
may be added later, so for one your app does not know, go by `ok`. `message` is
for people to read, not for programs, and can be `null`. `owned` says whether an item that
`lookup` found is owned: it is `false` for one that is only on the wishlist. In
every other answer it is `null`. `item_id`, `title` and `authors` are `null` when
the answer names no item: with `not_found`, `not_owned`, `legacy_incomplete`,
`needs_choice`, `error`, and for a private item. `authors` is also `null` when
Shelf has none for the item.

| `status` | `ok` | meaning |
|---|---|---|
| `added` | `true` | Filed as a new item |
| `wishlisted` | `true` | Filed on the wishlist |
| `restored` | `true` | Brought back from Trash |
| `promoted` | `true` | Was on the wishlist, now owned |
| `duplicate` | `true` | Already in the library |
| `found` | `true` | `lookup` found it, owned or on the wishlist |
| `moved` | `true` | Moved to the location |
| `not_changed` | `false` | Already in the library, and nothing was changed |
| `checked_out` | `true` | Lent |
| `returned` | `true` | Checked back in |
| `not_found` | `false` | No record for this barcode |
| `not_owned` | `false` | `move`, `lookup`, `lend` or `return` of something not in the library |
| `already_checked_out` | `false` | Already lent; `message` says to whom |
| `not_checked_out` | `false` | Nothing to return |
| `in_trash` | `false` | The item is in Trash; nothing was done |
| `copy_left` | `false` | That copy has left the library; nothing was done |
| `legacy_incomplete` | `false` | An old book barcode, missing the 5 digits beside it |
| `needs_choice` | `false` | Shelf needs someone to pick between matches or to confirm the details. Nothing was changed; finish on the web |
| `error` | `false` | Refused; `message` says why |

**Magazines.** Only `add` and `wishlist` know a magazine's barcode (it starts with
`977`). An issue you have answers `duplicate`, if the 5 digits beside the barcode
are in `code`; any other one answers `needs_choice`, because someone must confirm
the issue on the Scan page. `lookup`, `move`, `lend` and `return` answer
`not_owned`, also for an issue you have. Lend or return it by its id. No answer
says that an issue is in Trash.

**Private items.** A scan of an item marked private answers only that it is already in the library,
with no id, title, authors or `owned`, and changes nothing: `duplicate` for `add`,
`wishlist` and `lookup`, and `not_changed` for `move`, `lend` and `return`. A
private item of another type with the same ISBN does not stop `add` or `wishlist`
from filing yours. A product barcode (on a disc or a game, say) is looked up
whatever the type, so there the answer is `duplicate` and nothing is filed.
If you have another item with the same code, a scan acts on that one and does not
mention the private item. `add` and `wishlist` have two exceptions, where they
still answer `duplicate` and file nothing: a product barcode when yours is in
Trash, and an ISBN when the private item has the type you are adding and yours has
another type or is in Trash. An app can then tell that a private item has the code.
A private item is protected by whatever route the scan reaches it, in Trash or not. Lending
or returning a private item by its id answers `404`, as if it were not there.

## Errors

| status | body `error` | when |
|---|---|---|
| `400` | `bad_request` | The body cannot be read, for example because it is not UTF-8 |
| `401` | `unauthorized` | No credential, or a token that is wrong or revoked |
| `403` | `forbidden` | A write, or `GET /borrowers`, with a token that cannot write; a method other than `GET`, `HEAD` or `POST` with a token; a call from another site (see [Authentication](#authentication)); or the signed-in person's role does not allow it |
| `403` | `feature_disabled` | The route's feature is off; `feature` names it. `/lend`, `/return` and `/borrowers` need Lending. (A scan with `mode` `lend` or `return` then answers `200` with the status `error`.) A browser opening the address gets the "turned off" page instead |
| `404` | `not_found` | No item has this id, it is in Trash, or (for a cover) it has no cover. Also an address that does not exist |
| `405` | `method_not_allowed` | The address exists, but not for this method: a `POST` to a route that only reads, or a `GET` on `/scan`. The `Allow` header names the methods that work |
| `413` | — | The body is larger than Shelf accepts. The answer is plain text |
| `422` | `invalid_parameter` | A body field is unknown, missing or has a wrong value, the body is not JSON, or an id in the address is not a whole number. `parameter` names the field, or is `body`. On `/items`, also a query parameter that is unknown, repeated or out of range; the other routes ignore query parameters |
| `429` | — | Over the token's 60 requests a minute, or the sender's IP address is over its own limit. The body is the plain text `Rate limit exceeded`. The `Retry-After` header gives the wait in whole seconds |
| `500` | — | A fault in Shelf. The answer is plain text |

Every JSON error body has `"ok": false`, `error` and a `message` for people to
read. An unknown address, a wrong method and a body that cannot be read also
have `detail`.

## The schema

`GET /api/v1/openapi.json` is an OpenAPI 3 document for `/api/v1` and nothing
else. It needs the same token. Load it into a client to browse the routes and
try them:

- **Swagger Editor or Bruno:** save the file first, then import it:
  ```bash
  curl -k -H "Authorization: Bearer shelf_…" \
    https://shelf.lan:18888/api/v1/openapi.json -o shelf-api.json
  ```
  The document declares a bearer scheme; give the client your token as its
  bearer token.
- **Postman:** Import → Link, with the URL above, and add the
  `Authorization: Bearer shelf_…` header. Turn off SSL certificate
  verification in Settings for a self-signed Shelf.

Shelf has no in-app API browser. FastAPI's own `/docs`, `/redoc` and
`/openapi.json` pages are turned off.

## Versioning

Within v1, changes are **additive only**: a later release may add routes,
fields and optional parameters. Removing or renaming a field, or changing
its type or meaning, would be a new version, `/api/v2`, and `/api/v1` would
keep working beside it. A test in Shelf's suite pins every v1 field, so a
removal cannot ship by accident.

Write scripts to ignore fields they do not know.
