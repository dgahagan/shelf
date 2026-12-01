# Architecture

A single FastAPI process, a SQLite file, server-rendered HTML with HTMX
swaps and small Alpine.js components. No queue, no cache server, no
separate frontend build beyond Tailwind.

## Request path

Middleware, outermost first (`app/main.py`):

0. **BasePathHeaders** — *installed only when `SHELF_BASE_PATH` is set*
   (`app/base_path.py`). Shelf can sit behind a proxy that strips a URL
   prefix; inbound paths then arrive prefix-free, so no other stage or route
   knows about it. This stage prefixes the one channel templates and scripts
   cannot reach: the root-relative URL in every `Location`, `HX-Redirect`,
   `HX-Location` and `Refresh` header, including the ones the stages below
   return themselves. An absolute URL on the request's own host — Starlette's
   trailing-slash redirect — becomes the prefixed path. It leaves
   protocol-relative, foreign absolute and already-prefixed values alone,
   never decodes a value, and is pure ASGI so streamed bodies pass through
   unbuffered. The session cookies are scoped to the sub-path, and
   `auth.read_cookie` reads the scoped one when the host also holds a
   same-name cookie at `/`.
1. **BodyLimit** (`app/body_limit.py`) — refuses an oversized request body
   with `413` before any stage reads it. Each request gets one ceiling: an
   upload route's comes from the constant the route itself enforces plus
   multipart overhead (archive import and database restore 500 MB, intake
   300 MB in total, CSV 50 MB, covers 10 MB); `POST /login`, `/setup` and
   `/join/…` get 64 KiB (`AUTH_FORM_CEILING`); everything else 6 MiB. A declared `Content-Length` over the ceiling
   is answered without calling the app; a chunked body is counted as it is
   read and cut off at the chunk that crosses the ceiling. The ceilings live in
   one table that imports the route constants, and
   `tests/test_body_limit_table.py` holds it to the routes in both directions,
   so an upload route without a row fails closed rather than unnoticed. Pure
   ASGI, like BasePathHeaders: it never buffers or reads the body itself and
   never touches a response, so event streams pass unbuffered. It sits outside
   RateLimit, so a refused body is charged to no bucket. An htmx request's
   `413` carries an error toast.
2. **SecurityHeaders** — strict CSP (no `unsafe-inline`/`unsafe-eval`, no
   third-party origins), frame/denial headers, and HSTS only when
   `request.url.scheme` is `https`.
3. **RateLimit** — per-IP sliding window on `/api/`, `/share/`, `/join/`,
   `/login`, `/setup`. **A share page's covers are not charged:** `/share/{token}/cover/{id}`
   passes straight through, because one share page lazily loads up to 500
   covers against 60 a minute; the link's 128-bit token is the defence, and
   the page itself, `/share/{token}`, is still charged. **Sign-in has its own bucket:** `POST /login`, `POST /setup` and
   `POST /join/…` (an invite can create an account) charge a `login:` bucket of 10 a minute keyed on the client's IPv4 address
   or IPv6 /64, and not the per-IP bucket, so browsing cannot lock a user out
   of signing in and an IPv6 client cannot rotate addresses inside its /64. The client IP is the socket peer, and the one header the limiter
   reads is `Authorization`, on `/api/v1/` only: a bearer credential there
   draws on its own bucket, keyed on a hash of the credential as the auth
   branch parses it (60 a minute), while the IP bucket is checked but not
   charged; a request the auth branch refuses with `401` is then charged to
   the IP, so rotating random tokens escapes nothing. The limiter never holds
   a raw token. uvicorn's proxy-headers middleware rewrites the peer for proxies
   listed in `SHELF_TRUST_PROXY` (handed to it as `FORWARDED_ALLOW_IPS` by
   `entrypoint.sh`), walking `X-Forwarded-For` right to left and skipping
   every trusted hop.
4. **Auth** — under `/api/v1/` a request carrying an `Authorization` header
   takes the **bearer branch** first: only `GET`/`HEAD` with a valid
   `Bearer` token passes (`api_tokens.resolve`), as its user capped at
   viewer, and the cookie is ignored. Anything else there — another method, a
   bad or revoked token, another scheme — answers `401` JSON with
   `WWW-Authenticate: Bearer`, never a redirect, and so does a `/api/v1/`
   request with neither header nor session. The bearer branch skips the
   `/setup` and `/login` redirects and the sliding refresh (a cookie minted
   from the capped user would demote the session). **A bearer token
   authenticates only `GET` under `/api/v1/` and never above viewer**; on
   every other path the header is not read. Otherwise: JWT in an HTTP-only
   cookie, `Secure` only when `request.url.scheme` is `https`; redirects to
   `/setup` when
   no users exist, `/login` when unauthenticated; sliding refresh past the
   token's half-life. Identity is read from the `users` row on every request,
   and the role from the user's `household_members` row for the **active
   library** (`auth.resolve_memberships`; see *Households*): the JWT proves the
   session and does not carry either, so a token whose version or username no
   longer matches the row is no session, a role change applies on the next
   request with no sign-out, and a refreshed token is minted from the row.
   Library routes are gated with `require_role` (`admin` / `editor` /
   `viewer`, the active library's owner / member / viewer), instance routes
   with `require_server_admin`, and the Settings page with
   `require_settings_access` (either). Session length is
   `SHELF_SESSION_DAYS` (default 7). The session cookie stays
   `SameSite=Strict`, so a browser withholds it on a navigation that starts on
   another site. A cross-site **page** navigation without a session (`GET`,
   `Sec-Fetch-Mode: navigate`, `Sec-Fetch-Site: cross-site`) therefore gets one
   empty `200` with `Refresh: 0` to the same path, which the browser re-requests
   same-origin with the cookie; `/login` itself included. Never on `/api/`:
   the GET event streams there (Hardcover export and import, synopsis
   backfill, cover bulk retry, Komga / RomM / Audiobookshelf sync, valuation)
   do real work, and the CSRF stage refuses a foreign `/api/` request of every
   method.
   Auth also sets the request's **UI locale** (`app/i18n.py`): the user's
   `users.language` if set, else the best supported `Accept-Language` tag,
   else English. It lives in a contextvar set before `call_next`, so the
   route, its templates and the JS catalog all read the same value. The
   browser's tag is set before the skip-prefix return, so `/share/` pages,
   which skip Auth, still follow it. **Auth skips only `/static/`, `/share/`
   and `/join/`** (`_SKIP_AUTH_PREFIXES`). `/join/` resolves its optional
   session itself (`app/routers/join.py`), and so decides for itself the three
   things the skip bypasses: the zero-user `/setup` redirect (with no users,
   every invite is invalid), the no-library page (a user with no library is
   who an invite is for) and the sliding refresh. Ahead of the skip, a
   cookie-less cross-site `GET /join/…` navigation gets the same one-time
   `Refresh` bounce as any other page, so a signed-in user who opens an
   invite from webmail arrives with the session and sees **Accept**.
   `/covers/` is not among the skips: a cover file needs a session of any
   role, and is served `Cache-Control: private, no-cache` so no shared cache
   keeps a copy.
   Auth also opens the request's **household scope** (see *Households*
   below): its first statement clears the `current_household` and
   `current_user` contextvars, and once the user resolves it sets the active
   library and the signed-in user. A signed-in user
   with no membership gets `403` everywhere but the auth paths (`/logout`
   stays reachable) and `/join/`: a page navigation gets the standalone
   `no_library.html` page, in the user's saved language; an `/api/` or htmx
   request gets the plain text `No library membership`. A server admin is no
   exception. A bearer whose token's library the user has left gets the
   `/api/v1` 401. The CSRF stage reads
   its own list, `_SKIP_CSRF_PREFIXES`; the two hold the same prefixes today,
   and are separate constants so that editing one is a decision about one. All of this runs unless `SHELF_I18N`
   is an off-word (`i18n.enabled()`); then every request stays English and the
   Account page hides the picker.
5. **CSRF** — first a **fetch-metadata gate**, then the double-submit token.
   The gate refuses (`403 Cross-site request refused`) a request that a page
   on another site, subdomain or port started, when it mutates (any path,
   `/login`, `/setup` and `/logout` included) or is under `/api/` (any method,
   which covers the GET event streams). The browser's own `Sec-Fetch-Site`
   decides when present: only `same-origin` and `none` pass. Without it, the
   `Origin` host and port must equal `Host` (scheme ignored, since a TLS proxy
   changes it; `null` is refused). With neither header — a script, `curl`, an
   `/api/v1` bearer client — the token check alone applies. `SameSite=Strict`
   does not do this job: a sibling subdomain or another port on the same host
   is the *same site*, sends the session cookie, and can read or plant
   `csrf_token`. The gate sits inside Auth, so an anonymous request to a
   protected path still gets Auth's redirect first. Then the token: an
   `X-CSRF-Token` header (HTMX, fetch) or `_csrf` form field must match the
   `csrf_token` cookie on mutating requests outside the skip paths.

**The browser's scheme is `request.url.scheme`, and only that.** uvicorn sets
it from `X-Forwarded-Proto`, but only for peers listed in `SHELF_TRUST_PROXY`
(or `127.0.0.1` when unset); from any other peer the header is ignored. The
cookie's `Secure` flag and HSTS both key off it, so they are right under the
built-in TLS listener, behind a trusted TLS proxy with `SHELF_TLS=off`, and on
plain HTTP alike. There is deliberately no second switch for either. Anything else that needs the
browser-facing scheme, such as OIDC redirect URIs (#89), must use the same rule.

Routes live in `app/routers/`, one module per feature. Pages render full
templates; HTMX endpoints render fragments from `app/templates/fragments/`.
`TemplateResponse` is wrapped to inject `user`, `nav_tabs`, `trash_nag`,
`household` (the active library, with a translatable `role_label`) and
`households` (every membership) into every context. The last two are built
from the user dict Auth already resolved, with no second query and no Jinja
global, and are `None` and `[]` with no library. `trash_nag` is the owner's
Trash banner state, per library: the wrapper checks the role **before** any
service call, so a non-owner render runs no Trash code and no query, and an owner render reads `trash.expired_count()`'s
one-hour module cache. A failed read means no banner for that render, never a
failed page; `base.html` guards on `{% if trash_nag %}`, so a hand-built
environment without the key still renders.

### The `/api/v1` surface

**Only `/api/v1` is a contract; other `/api/` routes may change in any
release.** They are the UI's HTMX endpoints and answer HTML fragments.
`app/routers/api_v1.py` holds the versioned JSON routes — `stats`, `items`,
`items/{id}`, `items/{id}/cover`, `loans`, `series`, `upcoming` and
`openapi.json` — all `GET`+`HEAD`, all `no-store`, each gated by role, then
`api`, then the feature that owns its data (listed in that feature's
`routes`, so the registry lints see it). The bearer branch of `AuthMiddleware`
reads a token on this prefix and nowhere else (G117). Every route declares a
`response_model`, except the cover route, which serves bytes and is the one
pinned exemption; `tests/test_api_v1_contract.py` pins every model's field set
to the additive-only promise in `docs/API.md`.

**One query per fact.** A v1 route never carries its own SQL for something a
page already reads. `app/services/browse_query.py` pages the Browse item set
for `/browse`, `/api/search` and `/api/v1/items` alike — so a new
`BrowseFilter` reaches all three, and the v1 list refuses (`422`) any query
key the registry does not name. `app/services/series_list.py` serves `/series`
and `/api/v1/series`; `checkouts.get_open_loans` shares `OVERDUE_CONDITION`
with the overdue list and the stats count.

**The schema.** FastAPI's own `/docs`, `/redoc` and `/openapi.json` are off
(`docs_url=None`, `redoc_url=None`, `openapi_url=None`): the default schema
listed every internal route, and both UIs load CDN scripts the CSP refuses.
`/api/v1/openapi.json` is built once per process from the v1 router alone,
with a bearer security scheme, `SHELF_BASE_PATH` as its server, and the HEAD
operations left out (FastAPI gives them the GET's operationId).

### Feature flags

**Flags gate surfaces and schedulers, never schema and never data.** Optional
features (`app/features.py`, the `FEATURES` registry) can be turned off by a
server admin in Settings → Features, for every library at once. Migrations run in full and every table exists
whatever the flags say; disabling hides and refuses, enabling re-reveals
everything, including rows written in between. Archive export and import
ignore flags. Core surfaces (scan, Browse, items, copies, locations, tags,
Trash, settings, users, backup, archive, logs) are not registered and cannot
be turned off.

- **Storage.** One `settings` row per feature, `feature.<key>`. Only the exact
  value `"0"` disables; an absent row means enabled, so an upgrade changes
  nothing. Reads go through a module cache that every write path invalidates
  twice — immediately and again after its transaction commits
  (`database.after_commit`), with a generation guard on the refill, so a
  concurrent read cannot re-cache the pre-commit value.
- **Profiles are not stored.** Each registry entry names the smallest profile
  it belongs to (`standard` or `everything`; Minimal is core only).
  `apply_profile` writes every `feature.<key>` row inside the caller's
  transaction, and the install's profile is derived from the flags on each
  read, so a hand-flipped switch reads as Custom. `/setup` applies the chosen profile in the same
  transaction as the first admin's insert: no install holds an admin and half
  a profile.
- **The gate is a route dependency, not a middleware.**
  `require_feature(key)` runs after the middlewares above and is declared
  **after** the route's `require_role`, so a user without the role gets the
  role refusal and never learns from the disabled page what a route is for.
  While the feature is off it answers an `EventSource` request with one SSE
  `type:error` frame (the browser hides a 403's body from a stream), a native
  form post or link (`Sec-Fetch-Mode: navigate`) and an HTML page with
  `feature_disabled.html` (with an Enable form for server admins), an htmx request
  with a 403 and an `HX-Trigger` toast, and any other `/api/` request with a
  403 JSON body.
- **Use is gated, configuration is not.** Each integration's status, settings,
  test and library/platform routes stay reachable while it is off, as do
  `/api/tmdb/test-key` (TMDb is core DVD scanning), the periodical 977
  scan-confirmation routes (they belong to scanning) and `/sw.js`.
- **The share page is gated inline.** `/share/{token}` has no user, so a
  disabled Sharing feature takes the same statement as an unknown token and
  answers byte for byte like one: an anonymous visitor cannot tell that
  sharing exists and is off. Its cover route, `/share/{token}/cover/{id}`, is
  gated the same way and answers every miss with those same bytes. The `lend` and `return` scan modes refuse inside
  `items_scan_modes.py` through the scan card's existing error arm.
- **The registry lint** (`tests/test_features.py`) walks `app.routes` like the
  nav census: every route in a feature's module is gated by it or listed in
  its `ungated`/`inline` exemptions with a reason, no other route carries a
  gate, every exemption names a real route, every nav tab belongs to exactly
  one feature or to `CORE_NAV_TABS`, and every gate resolves after its role
  check.
- **The render census** (`tests/test_feature_sweep.py`) is its page-level
  counterpart: with each feature off in turn, the pages that stay on carry
  none of its gated URLs and none of its registry `client` names (the
  scripts and Alpine components its JS reaches routes through); with
  everything on, each swept feature's references render.

The nav drops a disabled feature's tab in `visible_tabs`, beside the role and
integration checks. Manual tab hiding (Settings → Navigation) stays
presentation only: a hidden tab's routes keep serving.

**Collector tools** (`collector`) is the copy-label feature: three routers in
`app/routers/labels.py` — the pages (`GET /labels`, `GET /labels/sheet`), the
API under `/api/labels/` (count, bulk assign) and the per-copy
`POST /api/items/{item_id}/copies/{copy_id}/assign-code` — every route editor
then feature. Its domain logic is `app/services/copy_labels.py` (prefix, next
code, scopes, sheet selection, label presets) and `app/services/code128.py`
(a pure-Python Code 128 encoder emitting inline SVG `<rect>`s, so the print page
needs no script under the CSP). Migration 44 starts it off where Valuation is
off, because a feature with no flag row reads as on. **The prefix is read
before any write lock**: an invalid stored value logs, and a log under
`BEGIN IMMEDIATE` waits out the busy timeout and is dropped.
It also owns **audits**, two routers in `app/routers/audits.py`: the pages
(`GET /audits`, `GET /audits/{audit_id}`, editor then feature) and the API
under `/api/audits/`. Three of those — `POST /api/audits` (start),
`GET /api/audits/summary` and `POST /api/audits/{audit_id}/finish` — are the
Scan page's audit strip and are declared `ungated` in the registry, because
Inventory mode is core: with the feature off an audit still runs and records;
only the report pages refuse. The report's row actions (`resolve`, `missing`,
`notes`, and `DELETE`, admin) are gated. The domain logic is
`app/services/audits.py`; the Inventory scan arm writes entries through it in
the same `BEGIN IMMEDIATE` as its decision.
And it owns the **duplicate finder**, two routers in
`app/routers/duplicates.py`: the page (`GET /duplicates`) and
`POST`/`DELETE /api/duplicates/dismiss`, every route **admin** then feature —
admin because the merge it fronts, the existing `POST /api/items/merge`, is
admin. The grouping is `app/services/duplicates.py`. A merge of several records
is one transaction: a refusal on any target rolls back the targets already
merged, so an `ok: false` answer means nothing was written.

**Release radar** (`release_radar`, profile Everything) is the watched-series
feature and depends on **Hardcover**: every one of its routes declares
`require_feature("release_radar")` **and** `require_feature("hardcover")`, so
those routes are listed in both entries' `routes`, and the daily pass checks
both flags. It owns one module, `app/routers/upcoming.py` (`GET /upcoming`,
viewer, and `POST /api/upcoming/{release_id}/dismiss`, editor), and two routes
in `app/routers/series.py`, which `series` owns: `POST
/api/series/{name:path}/watch` and `POST /api/series/watch-all` (declared
above every `{name:path}` route), each gated `series`, `release_radar`,
`hardcover`. Its settings route, `POST /api/settings/release-radar`, is
configuration and ungated. The pass is under *Background tasks*.

**API tokens** (`api`, Everything profile) owns two modules:
`app/routers/api_v1.py` (`GET /api/v1/stats`, viewer — the versioned JSON
surface, every route declaring a `response_model`, which a test enforces) and
`app/routers/api_tokens.py` (`/api/tokens`: list own and create, viewer;
revoke own, viewer, or any, server admin; `GET /api/tokens/all`, server
admin). Its client
components are the Account page's `apiTokensPanel` and Settings → Users'
`adminTokensPanel`. It starts **off on upgrade**: migration 53 writes
`feature.api = '0'` with `INSERT OR IGNORE … WHERE EXISTS (SELECT 1 FROM
users)`. On a fresh install `users` does not exist yet when the numbered
migrations replay, the `no such table` is forgiven (it is a
`MIGRATION_TABLES` table), and the setup wizard's profile writes the row.
`stats` does not gate `/api/v1/stats`; its sections are `null` when
`lending`, `valuation`, or `release_radar`/`hardcover` are off.

**Trash** is two routers in `app/routers/trash.py`, registered separately: the
unprefixed page (`GET /trash`, editor) and the API under `/api/trash/` —
restore an item or copy (editor), delete permanently, **Empty expired** and
dismiss the banner (admin). Every role check is per route; there is no
router-level dependency, so the editor/admin split is visible at each
decorator. The API is rate-limited and CSRF-checked like any `/api/` route.
Every mutating Trash route takes `BEGIN IMMEDIATE` before the read that decides
what to act on.

## Households (the tenancy seam)

Every tenant row belongs to one household. The UI calls a household a
**library**; the schema and the code say household. Shelf ships with one,
`households` row 1 (`Library`, or the name given at `/setup`), and an upgrade
puts every existing row and user in it. `household_members` maps users to
households with a role (`owner`/`member`/`viewer`). A server admin creates
more households (`POST /api/libraries`), and people join them by invite.

**Two kinds of authority, kept apart.**

- **The library role** is the `household_members.role` of the *active*
  library. It is declared once, in `app/household.py`:
  `MEMBER_TO_GATE = {"owner": "admin", "member": "editor", "viewer": "viewer"}`.
  Every `require_role(...)` and every `user.role` template branch keeps the
  gate word, so **`admin` in code means the active library's owner**, never
  the server's administrator; wherever this document calls a route *admin*,
  it is an owner route. A user with no membership has role `None`, which
  every level refuses.
- **The server admin** is `users.is_server_admin`, a flag for instance
  duties: settings, integrations and their syncs, features, accounts,
  libraries, backup and restore, every user's API tokens, and logs. It is
  checked by `require_server_admin()` and grants no access to any library's
  data. The last server admin cannot lose the flag or be deleted; changing it
  bumps the account's `token_version`, which ends its sessions (a request that
  matches the stored flag changes nothing and bumps nothing). A server admin
  who drops their own flag gets this session re-issued at the new version.
- **`users.role` is a legacy mirror**, kept for one release so a rolled-back
  image still finds a role. `membership.sync_legacy_role` rewrites it, in the
  same transaction as every membership write, to the gate word of the user's
  lowest-id membership (`viewer` with none). No gate or template reads it;
  sign-in still copies it into the JWT's `role` claim, which nothing checks.

**The gate census pins the split.** `tests/test_gate_census.py` classifies
every registered route: instance routes (`require_server_admin()`) are pinned
by method and path, ungated routes in their own list, the Settings page as
either (`require_settings_access()`, a server admin or the active library's
owner), and everything else is a library route gated on the active library.
A new route that is not classified fails the test. Settings itself renders by
capability: each card follows the gate of the routes its controls call, and a
tab shows only when it holds a card the user can see.

**The active library.** `auth.resolve_memberships(db, user_id, wanted)` reads
every membership of the user on every request, ordered by household id. The
active one is the household `wanted` names when the user belongs to it, else
the lowest. `wanted` comes from the `shelf_library` cookie: `HttpOnly`,
`SameSite=Strict`, `Secure` following the request scheme, scoped to the base
path, one year. **The cookie is a hint and grants nothing**: a value naming a
library the user is not in, or not an integer, is ignored. The switch route
(`POST /api/libraries/{id}/switch`) and a successful join set it; leaving the
active library deletes it; login, `/setup` and logout leave it alone. The
switch and leave routes check the caller's membership against the
`households` list Auth already resolved, and answer a library the caller is
not in with `404`, the same as one that does not exist. Every other
library-scoped route (`/api/library/…`, the Sharing page) takes no library id
and acts on the active one. A membership removed takes effect on the next
request.

**Invites** (`app/services/invites.py`, `app/routers/join.py`). An owner
creates a single-use link for a role, with an optional label (at most 100
characters) and an expiry of 1 to 7 days (default 7; a value outside is
refused, not clamped). A library holds at most 25 unused invites, expired ones
included, enforced inside the `INSERT … SELECT … WHERE (count) < 25`. The raw
token exists only in the create response (`no-store`); `household_invites`
holds its SHA-256, as `api_tokens` does, so a database copy cannot be replayed
as a link. **Consumed means `used_at IS NOT NULL`**; a revoke deletes the row.
`GET`/`POST /join/{token}` give **one invalid answer** — the same `404` page,
byte for byte — for an unknown, used, expired, revoked or over-length (more
than 64 characters) token, and for any token on a server with no users, so an
invite can never create the first account. A valid link offers sign-up to an
anonymous visitor and **Accept** to a signed-in one; the new account (on
sign-up), the consumption and the membership commit in one `BEGIN
IMMEDIATE`. Every `/join/` response is `no-store` and `noindex`, and the page
sends no referrer. `/join/` skips the CSRF token check (the fetch-metadata gate
still refuses a cross-site `POST`), charges a `POST` to the sign-in bucket,
and takes the auth-form body ceiling. `TokenPathAccessFilter` rewrites the
token out of the access log (see *Security posture*).

**Membership writes** (`app/services/membership.py`) take the caller's
connection, and each one that reads a count and then writes asserts it runs
inside the caller's `BEGIN IMMEDIATE`, so two requests cannot both pass a
guard. The guards: a library's last owner cannot be demoted, removed, or
deleted with their account; the last server admin cannot lose the flag or be
deleted. Deleting an account removes it from every library.

**The invariant: every tenant read goes through a scoped `*_live` view; an
unscoped connection reads nothing.**

- **The scope is per connection.** `get_db()` creates a TEMP table `_scope`
  on every connection and copies the `current_household` and `current_user`
  contextvars into its one row, `(household_id, user_id)`
  (`app/household.py`), once, when the connection opens. The user rides only
  with a household; `set_scope` leaves it NULL. Every scoped view
  filters on `household_id = (SELECT household_id FROM temp._scope)`, so a
  connection opened with no household sees an empty library. That is why
  `household_scope(hid)` must *enclose* the `get_db()` it means to scope: a
  scope entered after a connection opened does not reach it. The one named
  exception is the boot connection, which sets each row's household in turn
  with `household.set_scope` while it merges legacy `kids_book` rows.
- **Where the scope comes from.** A cookie request: Auth sets the active
  library (`household_id` rides in the user dict, resolved from the user's
  memberships on every request; the `shelf_library` cookie only picks among
  them). A bearer request: the library the token was made in. A share link: the token
  is resolved on a connection of its own, then the page's reads run inside
  the link's household, with no user. A bearer request carries the token's
  owner as its user. A background pass: it reads every household id,
  then runs its body once per household inside `household_scope(hid)`; its
  cadence check, stamp and summary stay instance-wide, outside the loop. The
  Audiobookshelf sync is the exception: its pass calls `sync()` once, and
  `sync()` scopes each ABS library to the one household it maps to
  (`audiobookshelf.library_targets`: the `abs_library_households` setting,
  else the lowest household id), whatever scope its caller set. A
  queued cover job carries the household it was queued under. The boot
  steps (migrations, `author_index.rebuild_all`) cover every household on
  purpose.
- **The views.** `items_live` and `copies_live` add the household to their
  existing trash predicate. Every other tenant table has a view that
  filters on household only, never on `deleted_at`: `locations_live`,
  `tags_live`, `borrowers_live`, `series_meta_live`, `share_links_live`,
  `release_watches_live`, `audit_sessions_live`, `valuation_history_live`,
  `scan_log_live`, `periodical_publications_live`, `checkouts_live` (a
  loan belongs to its item's household, trashed item or not), and
  `authors_live` (global rows, visible where one of this household's items
  uses them).
- **Writes.** `insert_item` stamps the connection's household (no caller
  can pass one), and an `INSERT` into any other direct table names
  `household_id`. Every `UPDATE` and `DELETE` on a direct table carries the
  household predicate, even after a scoped read of the same row, so an
  unscoped connection changes nothing. An upsert's `DO UPDATE` carries
  `WHERE <table>.household_id = excluded.household_id`.
- **Unique keys are per household.** ISBN and UPC slots, and location,
  tag, borrower, series, release-watch and periodical ISSN names, are
  unique within a household: each key leads with `household_id`, so two
  households may each hold the same ISBN or the same tag name, and neither
  write sees the other. What stays unique across the whole database, and
  why: copy barcodes and MusicBrainz release ids (their tables carry no
  household column, and SQLite cannot index across a join), so a clash
  there is reported without naming the holder; Komga and RomM ids
  (integration settings are instance-wide); authors (an author is not a
  household's); and the instance tables (users, settings, API tokens).
- **The guard.** `make check-deleted` (`scripts/check_items_live.py`) maps
  every tenant table to its view and enforces three rules over `app/`: a
  read goes through the view; an `INSERT` into a direct table names
  `household_id`; an `UPDATE` or `DELETE` on one carries the household
  predicate. Every allowlisted physical read states its household class.
  `household_members` and `household_invites` are direct tables for the write
  rules but have no view: a membership or an invite is read by its own key
  (a user's memberships, a token's hash), not by the connection's scope.
  `tests/test_household_isolation.py` walks every registered route as a
  second household and fails on a route it cannot classify.

**Personal state: the scope's user.** Four item columns are each user's own,
not the item's: `reading_status`, `date_started`, `date_finished` and
`hardcover_user_book_id` (`household.PERSONAL_ITEM_COLUMNS`). They live in
`user_item_state`, one row per `(user_id, item_id)`.

- **Reads need no change at the call site.** `items_live` is built per
  connection from `PRAGMA table_info(items)` (`_items_live_sql` in
  `app/database.py`), and each personal column is a correlated subquery on
  `user_item_state` for `(SELECT user_id FROM temp._scope)`, under the
  column's own name and in its own place. So every reader of `items_live`
  reads its own user's status. With no user in scope — a share page, a
  background connection outside `user_scope`, a migration — the four read
  NULL. Correlated subqueries rather than a `LEFT JOIN`: a view that is itself
  a join is materialised on the right side of the outer joins that read it
  (tag counts, the scan log); a one-table view flattens everywhere. The view
  is rebuilt on the boot connection after the migrations, so a column a
  migration adds joins it there too.
- **The physical columns are frozen.** They keep their pre-upgrade values,
  nothing reads them through the view, and nothing writes them. The
  write funnel (`item_write.update_item_fields`, `update_items_fields`,
  `insert_item`) peels the personal fields off and upserts them into the
  scope user's `user_item_state` row; a `None` clears that user's column and
  no one else's. A personal write with no user in scope raises
  `household.UserScopeMissing` before the funnel's first write, so a
  background writer of reading state needs `user_scope(uid)` as well as
  `household_scope(hid)`, both enclosing its `get_db()`. `make check-deleted`
  refuses any SQL `UPDATE items` or `INSERT INTO items` that names a personal
  column.
- **Reading history is personal too.** `reading_log.user_id` names whose entry
  it is; `get_reading_history` returns the scope user's rows only, and the
  status toggle stamps the user. A merge folds `user_item_state` per user
  (the kept item's non-empty row wins; an all-NULL row of its is replaced)
  and moves every log row to the kept item, each keeping its user.
- **What stays the library's:** everything else on an item — tags, the
  wishlist (`list_items`), copies, loans, series. A status change still stamps
  `items.updated_at`, so one member's toggle moves the item in every member's
  "recently updated" order.

## Data

SQLite in WAL mode at `data/shelf.db`, accessed with the stdlib `sqlite3`
module — hand-written SQL, no ORM. `app/database.py` holds the full
`SCHEMA` for fresh databases and an append-only, versioned `MIGRATIONS`
tuple for upgrades, tracked in `schema_version`. Migrations are idempotent
so an interrupted upgrade replays safely. An entry is one SQL statement or
one Python step. A step (the per-household key rebuilds) runs in one
transaction with `foreign_keys` off and `legacy_alter_table` on, because a
table rename re-checks every view, the per-connection TEMP ones included;
the step must not add a foreign-key violation. The boot runs `ANALYZE`
after any migration, or when no statistics exist yet, so the planner keeps
choosing ordered indexes; a boot with nothing to migrate writes nothing.

Main tables: `items` (everything — books, discs, games; ~38 columns incl.
`media_type`, `owned`, `reading_status`, `series_name`/`position`/`label`,
`location_id`, value columns, language, external ids), `item_copies`,
`locations`, `borrowers` + `checkouts` (`lent_by`, the user who made the
loan, `ON DELETE SET NULL`; NULL means "lender unknown" and nothing else —
every loan made before the column existed, and every loan an archive
imports), `tags` (`name` unique NOCASE within a household, plus a
nullable `media_type` **scope**) + `item_tags`, `authors` + `item_authors`
(the author index, below), `series_meta` (Hardcover
completeness), `reading_log` (with `user_id`, whose entry it is, `ON DELETE
CASCADE`), `user_item_state` (one user's `reading_status`, `date_started`,
`date_finished` and `hardcover_user_book_id` for one item, keyed `(user_id,
item_id)`, both `ON DELETE CASCADE`; the same four columns on `items` are
frozen pre-upgrade copies — see *Households → Personal state*),
`user_settings` (per-user key/value: the personal `hardcover_token` and
`notify_url`, encrypted with the same key and functions as the sensitive
`settings` rows, plus `notify_format`, `hc_last_sync` and
`loan_reminder_last_sent`; `app/services/user_settings.py`), `users` (with
`is_server_admin`, the instance flag, and `role`, a legacy mirror; see
*Households*), `households` +
`household_members` + `household_invites` (libraries, who is in each in which
role, and single-use invite links stored as a SHA-256 hash with `role`,
`label`, `expires_at`, `used_at`, and `created_by`/`used_by`
`ON DELETE SET NULL`), `settings` (k/v, secrets encrypted),
`share_links`, `scan_log`, `game_platforms`, `valuation_history`,
`price_history` (append-only list-price observations for wishlisted books,
one row per lookup, a `NULL` price recording a miss),
`cover_queue`, `lists` (named lists — one seeded row, `wishlist`) +
`list_items` (which items are on which list),
`legacy_book_mappings` (a confirmed legacy price-point
barcode -> ISBN-13 choice, constrained in the schema to a 17-digit barcode
and a 978/979 ISBN), `item_links`, and the per-family side tables described
below — `music_releases` + `music_media` + `music_tracks` +
`music_identifiers`, `periodical_publications` + `periodical_issues`,
`romm_records` and `komga_records`, `audit_sessions` + `audit_entries`
(shelf audits, below), `release_watches` + `upcoming_releases` (the release
radar, under *Background tasks*), `api_tokens` (below), and `duplicate_dismissals` (one row per pair of records
the user called *not duplicates*, stored `(min id, max id)` under a `CHECK`;
both ids `ON DELETE CASCADE`, so a purge removes the rows and a trash keeps
them).

**The series number is two columns.** `series_position` (REAL) is the key
every reader computes with: gap finding, the Hardcover position fallback,
series progress. `series_label` (TEXT) holds what the user typed (`3.10`,
`44a`) only when it differs from the number's own rendering. The invariant:
a label is shown only while its leading number still equals
`series_position`, so a provider that overwrites the number never has to
clear the label — the display falls back to the number. Members sort
naturally over the displayed text (3.9 < 3.10). `app/services/series_number.py`
owns the rule; templates use its `series_number` filter.

**`items.asin` is an inline edition identifier, nullable and deliberately
not unique.** It holds Audible's product id, upper-cased and checked for
shape (ten letters or digits) by `isbn.clean_asin` on every write path. It
sits beside `isbn` and `upc` rather than in a side table because it names an
edition, the same on every instance — which is also why the portable
archive exports it and not `abs_id`, a key into one user's server. It has a
plain index and no `UNIQUE`: Audiobookshelf can hold one ASIN in two
libraries, so a unique slot would make the second sync's insert fail on
correct data. Every writer that keys on it reads first instead.

**API tokens are stored as hashes.** An `api_tokens` row holds the SHA-256 of
the token (`token_hash`, unique — the lookup key, so no secret is compared in
Python), its first 12 characters for display, a name, and a `last_used_at`
that `resolve` rewrites at most once a minute and only when due. It carries
the first foreign key to `users` (`ON DELETE CASCADE`), so deleting a user
deletes their tokens; password and role changes do not. **A token reads the
library it was made in:** `household_id` (`ON DELETE CASCADE` to
`households`) is set at mint from the creator's active library
(`api_tokens.create` takes it as a required keyword, with no fallback), and
the upgrade gave each existing token its user's lowest membership.
`resolve` inner-joins `household_members` on the token's library and user, so
a token whose user has left that library, or whose library is `NULL`, resolves
to nothing; it never follows the browser's active library. Revoking is a hard
delete. The table is not in the portable archive. Neither are
`household_members` nor `household_invites`: like users and API tokens they
are instance data, and a database backup carries them.

**Audits: the entries are the record, the report is computed.** An
`audit_sessions` row is one audit — `scope` (`location` or `library`), its
`location_id` (`ON DELETE SET NULL`), a `location_name` snapshot taken at
start, `started_at`/`finished_at`, `notes`. An `audit_entries` row is one scan
recorded into it (`ON DELETE CASCADE` from the session) — `item_id`, `copy_id`
and the scan's `location_id`, each `ON DELETE SET NULL`, plus `raw_code`,
`result` (`confirmed` / `relocated` / `elsewhere` / `not_owned` / `in_trash`)
and `copy_specific`, set exactly when the scan named one copy. **A NULL foreign
key never carries domain meaning**: what kind of audit a session is reads from
`scope`, and whether an entry named a copy reads from `copy_specific`, so a
deleted location never turns its audit into a whole-library one and a purged
copy never turns its entry into one that confirms every sibling.
`item_copies.missing_since` (migration 47, a date) is the per-copy *missing*
mark an audit report sets; it is MIGRATIONS-only, like `position_order` and
`deleted_at`. The invariant: **an audit's expected set is computed from the
catalogue as it stands; its entries are the record.** `audits.build_report`
reconciles the two each time the report or the Scan-page strip is read —
nothing is frozen at finish — and `audits.expected_rows` is the one expected-set
query, which the Inventory scan arm's "is it here?" must agree with (copies
first, the seam only for an item with no live copy row). A location audit
whose location was deleted expects nothing, so its `confirmed` entries render
as Found straight from the entries. An `elsewhere` entry is resolved at most
once: a later `relocated` entry for the same item and location is its
resolution, which hides it from the report and makes `/resolve` refuse a
replay under the same write lock. Audits and the mark are not in the portable
archive.

**Duplicates: groups are computed, dismissals are the record.** A duplicate
group is computed per request from `items_live` — no cache, no stored key —
on one of two keys: an identifier key (`to_isbn13` of `isbn`, else `isbn10`,
else `upc` — the permissive helper, so a pre-#20 UPC filed in `isbn` meets its
correctly filed twin) or, only for rows with no identifier, a title + author
key (`title_match.fold_title` plus the first author's `name_key`). **A group
never crosses `media_type`; the periodical and music families are excluded;
an empty title fold never groups** (every CJK title folds to `""`). A group is
hidden while every pair in it is in `duplicate_dismissals`, read joined through
`items_live` on both sides. **A merge moves audit entries onto the kept
record**: `item_merge.reparent_children` re-points `audit_entries` with the
other child tables, so an audit report keeps the merged-away record's rows;
`price_history` and `duplicate_dismissals` are left to the cascade. Dismissals
are not in the portable archive.

**`tags.media_type` is an advisory scope, not a constraint.** NULL means the
tag is global. Nothing strips or refuses an association whose item is outside
the scope. The Settings tag manager is its only writer: a scope narrows the
suggestion lists (the item pages' datalist is built from `get_all_tags(db,
media_type=<the item's type>)`) and the manager counts each scoped tag's
out-of-scope items, and enforcement can be layered on top if it is ever
wanted. It is added in both places G1 requires: as `MIGRATIONS` entry
39 *and* in `MIGRATION_TABLES`' `CREATE TABLE tags`. That is the opposite of
the `deleted_at` columns below, and the difference is where the table is
created — `tags` is created by `executescript(MIGRATION_TABLES)`, which runs
*after* the migrations loop, so on a fresh database the ALTER is skipped as
benign and only the CREATE can supply the column.

**A boot-time step retires `kids_book`.** `_retire_kids_book(db)` runs beside
`_seed_game_platforms` at the end of `_run_migrations` and rewrites every
`kids_book` row to `book` carrying a `Kids` tag, merging into an existing
`book` twin where one shares its ISBN or barcode. It is Python rather than a
`MIGRATIONS` entry because a collision needs `item_merge.reparent_children`;
splitting the operation across SQL and Python would let an `INSERT INTO
item_tags` migration be benign-skipped while the row rewrite ran, leaving
books with no tag. It short-circuits on zero matching rows before taking any
lock, so a second boot does nothing. **It reads the physical `items` table**,
allowlisted by path in `scripts/check_items_live.py`: a trashed row must be
rewritten too, and the twin lookup predicts the row's household's
`UNIQUE(household_id, isbn, media_type)` collision, which a view that hides
trashed rows cannot do.

**The author index is derived, never edited.** `authors` (one row per person:
`name` as first indexed, `name_key` unique, `AUTOINCREMENT` so a freed id is
never handed to someone else) and `item_authors` (`item_id`, `author_id`,
`position`, `role`; `ON DELETE CASCADE` both ways, like `item_tags`) index
`items.authors`, which stays the record. The invariant: *`item_authors` equals
`authors.parse(items.authors)` for every physical row; it is written only by
`app/services/author_index.py`, called from the `item_write` funnel and one
boot step, and rebuilt whenever the parser version changes.* Trashed rows keep
their index rows, as with tags — every read reaches them through `items_live`.
The boot step, `author_index.rebuild_all`, runs after `_retire_kids_book`: when
`settings.authors_index_version` is absent or differs from
`authors.PARSER_VERSION` it re-indexes every physical row in one
`BEGIN IMMEDIATE` transaction (links replaced, authors upserted by key, so
unchanged names keep their ids) and records the version; otherwise it only
sweeps authors that a purge or merge left with no link, and writes nothing
when there are none. Archives exclude `settings`, so an imported library
rebuilds. The two tables live only in `MIGRATION_TABLES` — no numbered
migration, per `tests/test_schema_ownership.py`. `tests/test_item_write.py`
pins that no other module writes them.

**`kids_book` survives as an input alias.** `config.MEDIA_TYPE_ALIASES` maps
it to `book` and `canonical_media_type()` resolves it, so an old CSV, an old
archive or a device whose cached form still offers it keeps working. Routes
canonicalise above their own duplicate guards — a guard comparing the raw
value cannot match a twin stored under the canonical one — and
`item_write.validate_item_fields` is the backstop that makes it impossible
for a retired value to reach the table by any path.

**`items` and `item_copies` each carry `deleted_at TEXT DEFAULT NULL`, and it
is how Trash works.** Deleting an item or removing a copy stamps the column;
restoring clears it; every reader sees only unstamped rows (below). The column
landed on its own, ahead of Trash, so the read side could be repointed against
an unchanged test suite. Both columns are appended
`MIGRATIONS` entries and deliberately absent from `SCHEMA`'s `CREATE TABLE`
— `init_db()` runs `SCHEMA` and then replays every migration on a fresh
database, so a second copy of the column would raise `duplicate column name`
on every fresh install (`tests/test_schema_parity.py` pins both halves).

**Every connection carries a TEMP view `items_live`.** `get_db()` issues
`CREATE TEMP VIEW IF NOT EXISTS items_live AS SELECT * FROM items WHERE
deleted_at IS NULL` after its two PRAGMAs, and every read of `items` in `app/`
goes through that view rather than the physical table. Three properties of it
are load-bearing rather than stylistic:

- **`TEMP`, because a persistent view would make every backup unrestorable.**
  Backups are taken with `VACUUM INTO`, which copies the whole persistent
  schema, and the restore validator in `app/routers/settings.py` refuses any
  uploaded database containing a view — a view can embed arbitrary SQL. A
  persistent `items_live` would therefore be copied into every backup and
  rejected by Shelf's own restore. A TEMP view appears in `sqlite_temp_master`
  only, and a `VACUUM INTO` copy contains zero views.
- **`SELECT *`, not a column list**, so a later `ALTER TABLE items` needs no
  change here. Had the columns been frozen at creation, every subsequent
  migration would have silently broken every read.
- **Writes through the view fail loudly** — SQLite answers `cannot modify
  items_live because it is a view` — which gives the lint below a runtime
  backstop. Writes keep hitting the physical `items` table and were not
  repointed, and `item_write.py`'s `PRAGMA table_info(items)` still
  introspects the real table, so field-name validation is unaffected.

The trade the TEMP choice makes is that a connection bypassing `get_db()` has
no view and fails with `no such table: items_live`. That is loud rather than
silent, and the only other `sqlite3.connect` calls in the app operate on
uploaded temp files during a restore and never read items.

**A second TEMP view, `copies_live`, does the same for `item_copies`** — and it
**joins the items relation**, which is the design decision rather than an
implementation detail:

```sql
CREATE TEMP VIEW IF NOT EXISTS copies_live AS
SELECT c.* FROM item_copies c JOIN items i ON i.id = c.item_id
WHERE c.deleted_at IS NULL AND i.deleted_at IS NULL;
```

A copy is live only if **it** is untrashed **and its item** is untrashed. Two
things follow. Trashing an item needs no write to its copies at all, so a
restore can still tell the copies the user removed individually from the ones
that merely belonged to a trashed item — the alternative, cascading `deleted_at`
onto the copies, cannot, and would need a second column to remember why each row
was stamped. And the readers that never join the items relation — Shelf Fill's
per-location totals, `apply_copy_order`, `_append_copy_position` — stop counting
a trashed item's copies with no per-site predicate. One choke point rather than
twenty hand-written `WHERE` clauses, which is the same argument `items_live`
makes.

The same three properties are load-bearing here: `TEMP` for the backup reason
above, `c.*` rather than a frozen column list, and writes that fail with
`cannot modify copies_live because it is a view`. Measured on the SQLite the
container ships (3.46.1): a 500-copy location count costs 151 µs through the
view against 13 µs raw, the difference being a per-row primary-key probe into
`items`. At that size it changes no decision.

**`locations` is a tree, stored denormalised.** `label` is the node's own name
and `parent_id` its parent (`ON DELETE RESTRICT`, so a node with children
cannot be deleted out from under them); `name` holds the full path —
`Living Room / Bookcase / Shelf 1` — and stays unique within the household. The denormalised path
is deliberate: every existing reader of a location (the item page, Browse's
filter, CSV export, the archive, the scan card's Move and Inventory modes)
keeps working on `name` alone without learning the hierarchy. The cost is that
a rename or a re-parent must rewrite every descendant's `name`, which
`app/services/locations.py` does in one transaction, and which is also where
the two structural refusals live — a cycle (a node moved under its own
descendant) and a delete with children. Read the row's `label` when you want
the node, `name` when you want to show a place.

**`item_copies` separates the catalogue entry from the physical object.** An
item may have zero, one or many copies, each carrying what belongs to the
object rather than to the edition: `condition`, `acquired_date`,
`acquisition_source`, `acquisition_price`, `provenance`, `notes`, a
`copy_barcode` (unique across the collection) and its own `location_id`
(`ON DELETE SET NULL`). `(item_id, copy_number)` is unique and a partial
unique index allows at most one `is_primary = 1` row per item; permanently
deleting an item cascades to its copies (trashing one writes nothing to them). **`items.location_id` is the compatibility seam**:
`item_write.py` mirrors a written `location_id` into that item's primary copy
(creating it if needed), a null never invents a copy, and secondary copies are
never moved by the legacy field — see `app/services/item_copies.py` and
`docs/item-copies.md`. The upgrade backfill creates a primary
copy only for an item that is *both* owned and already located; `owned` alone
is not treated as evidence that a row is physical.

**The seam is no longer the whole story in the UI.** Since 0.38.0 (issue #116)
the item page, the audit report (`app/services/audits.py`), Scan's Inventory and
Lookup modes, and the portable archive all read the copies relation rather than
the seam, because a merged item legitimately has copies in two rooms and the
seam names only one. (They read it through `copies_live`, not the physical
table — see the read invariant below — except the archive export, which carries
Trash and so reads the physical table.)
Where an item has no copy rows at all — the conservative backfill leaves
wishlist rows without one — those readers fall back to the seam, which is then
the only answer there is. Browse, Scan's Move mode, the valuation report and
the Stats dashboard still group by the seam, deliberately: per-copy totals would
change the numbers on an insurance report, which is its own decision.

**`item_copies` has a write funnel.** `insert_copy` and `update_copy` in
`app/services/item_copies.py` are the only way a row reaches or changes in the
table, and `purge_copy` (Trash's Delete permanently, trashed copies only) /
`delete_copies_for_item` (the archive import's placeholder removal) the only
ways one leaves it, exactly as `item_write.py` is for `items`: column names are validated against
`PRAGMA table_info`, so an unknown column raises instead of being dropped, and
a location change clears the copy's location-scoped `position_order` unless the
caller sets one explicitly. `tests/test_item_write.py` enforces the funnel by
scanning `app/` for raw statements. Two set-based `INSERT ... SELECT` backfills
stay raw and are allowlisted by path — migration 26's, which runs before any
application code is importable, and `backfill_legacy_locations`. `add_copy`
and `trash_copy` sit above the row-level pair and hold the rules no caller
should reproduce: numbering a new copy above the item's highest, deciding
`is_primary` from what the item already has, and promoting the lowest-numbered
survivor when the primary is removed. See `docs/item-copies.md`.

**A copy also carries its place on the shelf.** `item_copies.position_order`
(migration 31) is the copy's rank within its location, and
it is read and written through the copy write funnel, and
`services/location_order.py` holds the ordering logic: `direct_copies`
orders NULLs last so a location that has never been arranged still lists
sensibly, `apply_copy_order` writes an explicit drag order, and
`auto_order_copies` fills it from one of the five keys in `_SORT_KEYS` — title,
creator, series, release, issue. Ordering belongs to the **copy** rather than to
the item for the same reason the table exists at all: two copies of one book are
two objects, and they may sit apart.

**Media families are declared in `app/config.py`, beside the types themselves.**
`MEDIA_TYPES` is the flat list of twelve; three frozensets name the families
over it — `BOOK_MEDIA_TYPES` (book, audiobook, eBook, comic, manga),
`PERIODICAL_MEDIA_TYPES` (magazine) and `MUSIC_MEDIA_TYPES` (vinyl, cassette,
cd, digital music). `dvd` and `video_game` belong to no family, deliberately.
Routes, templates and services share one membership test rather than each
re-deciding what counts as a book. `manga` is what the arrangement is for: it
needed a `MEDIA_TYPES` entry and a place in `BOOK_MEDIA_TYPES` and no table at
all, because it is read, carries an ISBN and belongs to a series like the rest of
that family.

**A family that needs more structure gets a side table keyed on `item_id`,
never a column on `items`.** `items` stays one row per catalogued thing and does
not grow a column per family:

- **Music.** `music_releases` is 1:1 with `items` (its primary key *is*
  `item_id`) and holds what belongs to a specific pressing — country, release
  date, label, catalogue number, packaging, format summary. `music_media` is the
  disc or side, `music_tracks` hangs off a medium, and `music_identifiers` holds
  barcodes and catalogue numbers. Two MusicBrainz ids do different jobs:
  `musicbrainz_release_id` is `UNIQUE`, which is what makes re-adding a release
  update rather than duplicate it, while `musicbrainz_release_group_id` is
  indexed and *not* unique — that is how the vinyl and the CD of one album find
  each other.
- **Periodicals.** `periodical_publications` is the ongoing thing, with a
  `COLLATE NOCASE` ISSN unique within its household (each household has its
  own publications); `periodical_issues` is 1:1 with `items` and
  points at it. So a run of one magazine is one publication row and many item
  rows, which is the whole reason the family is modelled separately from books.
  The ISSN is the publication's identity: a stored ISSN is never replaced
  by a different one, and a title match only lets an ISSN-less publication
  adopt its first ISSN. So same-titled editions — the US and UK *Wired* —
  stay separate publications.
  The family is named rather than hardcoded to `magazine` so journals and
  newspapers can join it without every consumer being rewritten.

**`item_links` connects two items, and a group is derived rather than stored.**
The table is a pair of `items` ids with a `link_type` — `format`, `related` or
`adaptation` — `UNIQUE(item_a_id, item_b_id)`, cascading from both sides.
`services/media_groups.py` treats a group as the *connected component* reachable
from a row, so linking A–B and B–C presents all three together and unlinking
splits the set without rewriting a group id anywhere.

The item page carries **two** surfaces over that one table, and the split is
deliberate. The older "Also available as:" block reads `link_type = 'format'`
only, because it asserts the same content in another format — which `related`
and `adaptation` are not. It is the shared fragment
`fragments/also_available_as.html`, which always renders its `#also-available-as`
target (empty when nothing is linked); a successful link or unlink response
carries it as an HTMX out-of-band swap beside the panel, so the block follows
the edit without a reload. The panel's own GETs and refused mutations send no
replacement. The **Related Media panel** (`routers/related_media.py`,
lazy-loaded into `item_detail.html` below the tags) shows the whole connected
group across all three types, labelling a direct link apart from a member
reached only through a third item. Its four endpoints sit under
`/api/related-media/` — panel, catalogue search, link, unlink — and the search
excludes every item already in the component, so a redundant edge cannot be
added merely to make a transitive member direct. Adding and removing need
editor or admin; the panel itself is readable by a viewer. Reads go through
`items_live`, so a trashed item leaves every panel, search and link target.
Only two callers infer a `format` link, and both after their own
transaction has committed, on a fresh connection:
`audiobookshelf.auto_link(origin_ids)` runs after every Audiobookshelf sync
for the synced rows, and after an Audible CSV import for the audiobooks it
created or matched. The sync runs it once per target household, inside that
household's scope and after that household's libraries are written, so a
`format` link never spans households. It links an origin to a live row of a different media
type that shares its ISBN, or else its normalized title and first author.
The title normalisation keeps letters of every script, and a title that
normalises to nothing never title-matches.
The Related Media panel never infers one: a `related` or `adaptation` link
exists because someone made it.

Secrets in `settings` are encrypted with a key kept *outside* the database
(`data/encryption.key` or `SHELF_ENCRYPTION_KEY`), so a DB backup contains
ciphertext only. Environment variables can override any secret.

## Metadata pipeline

A scan or title-search add runs `_lookup_metadata` → `_save_item`
(`app/routers/items.py`), also reused by Store Mode's queue flush and
Photo Intake's confirm step.

Books by ISBN, in order until one answers: national bibliography → Open
Library (ISBN → work → one request per author, up to five, each paced) →
Hardcover → Google Books. Hardcover additionally enriches series and
description when a token is present.

**Every author a provider reports is kept, through one funnel.** Open
Library, Hardcover and Google Books build `items.authors` with
`authors.join_names`: the provider's own order, blanks and exact repeats
dropped, comma-joined, `NULL` when nothing is left. Near-identical spellings
are deliberately *not* collapsed — `authors.matches()` treats "J. Smith" and
"John Smith" as one person, which is right for validating a lookup and wrong
for counting contributors. The funnel refuses a bare string (iterating one
would store its characters) and a bare mapping (iterating one would store
its keys), so a client whose payload may be a string wraps it at its own
call site, and a client with no parse guard of its own drops any other
shape before calling. BN (`bn.py`) uses the same funnel after MARC author-relator
filtering, preserving distinct coauthors. The other national-bibliography clients
build their own value: `dnb.py` joins a list that has
already been through MARC relator filtering and `matches()` de-duplication,
and `sbn.py` stores the record's single principal author. **Order is
load-bearing** — Stats "Top Authors", the scan enrichment funnel, Photo
Intake, the synopsis lookup, Audiobookshelf and Hardcover sync, and the
cover search all read position 0 as the primary author. Open Library's cap is
on author *keys*, applied before any request, so a long contributor list costs
at most four extra paced requests (~1.4 s) on an interactive scan.

**`authors.parse()` is `join_names` run backwards**, and it feeds the author
index (see Data). Its rule was measured against a real 622-row collection and
does no more than that table needed: split on commas; a bare `Jr.`/`Sr.`/`II`
/`III`/`IV` segment rejoins the name before it; a trailing ` - <one word>` is
a role (`Ken Liu - translator`) only when the word is a known credit word
(`_ROLE_WORDS`), so an unknown word or a longer dash phrase stays part of the
name; a leading `and ` is dropped; `&` and an inner ` and ` never split, so
`Simon & Garfunkel` stays one credit; repeats of a name key are dropped, first
wins. Identity is `name_key = " ".join(normalize(name))` — the same
normaliser `matches()` uses, and deliberately not `matches()` itself, which
would merge "J. Smith" into "John Smith". `normalize()` keeps letters in any
script, so a CJK, Cyrillic or Arabic name has a key. **Known limits,
accepted:** `Last, First` (`Williams, Robin`) reads as two authors — nothing in
the string tells it from two co-authors — and is fixed by editing the text;
`et al` has no rule (none measured). A rule change bumps `PARSER_VERSION`, and
the next boot re-indexes everything.

The national leg is a registry, `services/national.py`: unhyphenated ISBN-13
registration-group prefixes mapped to provider modules, resolved by
**longest** prefix match, so a narrow key can coexist with a broader one. It
currently serves nine providers — **BnF** (`services/bnf.py`, UNIMARC over SRU at
`catalogue.bnf.fr`) for the French-language 978-2 group and 979-10, **DNB** (`services/dnb.py`, MARC21 over SRU)
for 978-3, **OSZK NEKTÁR** (`services/oszk.py`, HUNMARC over Z39.50 at
`tagetes2.oszk.hu:1616/ANY`) for the Hungarian 978-615 and 978-963 groups,
**BN** (`services/bn.py`, MARC JSON from the public, keyless CC0 catalogue at
`data.bn.org.pl`) for the Polish 978-83 group,
**SBN** (`services/sbn.py`, flat JSON over ICCU's OPAC endpoint) for the Italian
978-88 and 979-12, **BNE** (`services/bne.py`, MARC21 over the public SRU endpoint
at `catalogo.bne.es`) for Spain-issued 978-84 and 979-13, **KB**
(`services/kb.py`, SPARQL over the Nederlandse
Bibliografie Totaal) for the Dutch 978-90 and 978-94 groups, **PORBASE**
(`services/porbase.py`, Dublin Core XML from the `urn.porbase.org` resolver) for
the Portuguese 978-972 and 978-989 groups, and **NeoDB** (`services/neodb.py`,
JSON from the public catalogue search at `neodb.social`) for the Chinese-language
978-7, 978-957, 978-986, 978-626, 978-962 and 978-988 groups. NeoDB's search is
full-text, so only a record whose `isbn` equals the scanned ISBN-13 is a hit.
PORBASE answers a miss with HTTP 200
and an `<error>` body, marks non-sorting articles with literal `?` or `<>`, and
mixes real series with "Fora de colecção" in `dc:relation`, so the client strips
the markers and reads no series. Keys are as wide as the group: the Italian `97888` and `97912` and Dutch `97890` and `97894` use
five digits so neighbouring registration groups are not captured.
The BNE SRU lookup is free, requires no credentials, and its catalogue metadata
is licensed under CC0. It supplies bibliographic fields only; it is not a cover,
description or series source. Its one-second host pacing is Shelf policy, not a
published BNE limit. **Hardcover enrichment and the existing cover cascade are
unchanged**; Hardcover matching remains ISBN-based. These registration groups
are Spain-issued ISBNs, not a promise of coverage for every Spanish-language
book worldwide.
All providers build stored bibliographic strings through
`services/bib_normalize.py`, so text is NFC and comparable.
An ISBN in no registered group skips the leg entirely and costs no request.
Adding a provider is a module plus a registry entry — no call-site change.
BN searches both ISBN-13 and its ISBN-10 equivalent in one paced request. Its
`isbnIssn` index also finds cancelled ISBNs and related editions, so only a
checksum-valid, exact MARC 020 $a identifies a hit; 020 $z and flattened display
fields do not. Metadata comes from the selected record's MARC, including author
relators and record language, not aggregate search fields. Five candidates, one
request, a five-second request deadline and a 512 KiB raw-body ceiling bound the
work; redirects, pagination and retries are not followed. Compressed responses
are rejected before body consumption. The host uses a conservative one-second
interval, not a claimed provider quota. Misses and provider failures retain the
existing fallback cascade. The recorded public fixture projections and capture
provenance are in `tests/fixtures/bn_README.md`.
NEKTÁR uses `yaz-client` and `pymarc`; it paces each query against
`tagetes2.oszk.hu` and accepts records only when a 020 ISBN exactly matches
the requested edition. Its five-second query timeout and provider diagnostics
stay server-side, while the scan surface receives only the normal provider
outcome and `oszk` identifier.
**The covers cascade and picker below are unchanged by this**: BN, BnF, OSZK, SBN, BNE and KB
contribute no cover source, and the DNB cover rung is a separate hand-written
prefix test in `services/covers.py`, not a read of this registry. NeoDB returns a
`cover_url` the way Google Books does, so its image is tried at the existing
provided-URL rung (after Open Library and Amazon); `neodb.social` is on the
cover allowlist. Any later
OSZK cover source needs its own request pacing, host configuration, URL
validation and a placement decision in the cover order and picker.

**Music and periodicals do not enter through `_lookup_metadata` at all.** Each
has its own page and its own provider, because neither is answered by an ISBN or
a retail UPC and neither produces a plain `items` row:

- **MusicBrainz** (`services/musicbrainz.py`) backs the Music page — search by
  title, artist, barcode or catalogue number, then a release fetch that carries
  media and tracks with it. It is a lookup of a *release*, not of a title, which
  is why the side tables above are keyed on the release MBID rather than on
  anything Shelf invents. `services/music_catalog.py` is what writes the item and
  its four tables in one transaction.
- **The ISSN portal** (`services/issn_portal.py`) resolves a 977 barcode's ISSN
  to a publication. `services/periodical_scan.py` reads the EAN and its
  supplement digits, and **the supplement is deliberately not trusted** to fill
  the issue number or date — it is not reliable enough to write unattended, so
  the user confirms those. After a genuine Portal miss (HTTP404 or a well-formed
  HTTP 200 with no exact publication), `services/crossref_journals.py` asks the
  fixed Crossref `/journals/{issn}` endpoint once. It requires a checksum-valid
  exact returned ISSN, caps the streamed body at 256 KiB and normalized text at 300
  characters, and uses conservative one-second host pacing and a ten-second
  request timeout. It follows neither redirects nor response links and supplies
  no artwork, description, issue identity or writes. A wrong valid ISSN is a
  miss; malformed JSON/envelopes/records are failures. Portal errors, refusals
  and throttling never invoke Crossref; Crossref404,429 and failures remain
  distinct provider outcomes. The confirmation card always retains the barcode
  and manual-entry path, even when either provider fails.
  When the portal's answer is wrong or missing, the confirmation card offers an
  **assisted search** (`services/periodical_google.py`): a Google Books query by
  magazine title, paced through `outbound.fetch` on the existing Google Books
  host. A chosen result only refills the card; the scanned EAN and supplement
  stay the issue's identity, and an ISSN is taken only when its check digit is
  valid. Nothing is written until the user confirms.
  **The entry point is `/api/scan`.** In Add and Wishlist mode, `_scan_isbn_inner`
  hands any code `periodicals.parse_barcode` accepts (13, 15 or 18 digits) to
  `routers/periodicals.render_scan_candidate`. This happens **before** the
  bare-legacy stop and the UPC dispatch, and it ignores the media-type hint,
  because 977 is GS1's ISSN prefix. The outcome is logged as
  `periodical_confirm`, an *info* scan status: the scan succeeded, but nothing
  is filed until the user confirms. Existing-item modes do not take this path,
  because `_find_item_by_barcode` cannot see a magazine issue. Shelf Fill calls
  the same dispatch, so it renders the card, and it places only an owned issue
  rescanned with its add-on (the `duplicate` card).
- **Discogs** (`services/discogs.py`) is optional exact-pressing enrichment on
  an existing Music item. `routers/music.py` searches concrete releases and
  validates a chosen release before `services/discogs_selection.py` stores only
  its Release ID in `music_identifiers` as `discogs_release_id`. MusicBrainz
  remains the canonical identity in `music_releases`; Discogs response metadata
  is fetched fresh on demand rather than copied into Shelf, and Discogs artwork
  or copy-level condition, acquisition and provenance data are not imported.
  The server admin's personal access token (`discogs_token`) remains a sensitive
  setting, and `api.discogs.com` is paced at 1 req/s, the published rate for
  authenticated requests.

- **Audnexus** (`services/audnexus.py`) answers for an audiobook by its
  **ASIN**, not its ISBN, so it sits outside the ISBN cascade too. It is the
  hosted API of `github.com/laxamentumtech/audnexus` (GPL-3.0; Shelf calls the
  API and links none of its code), republishing Audible's catalogue in one of
  ten marketplaces (`audible_region`). It is asked for a cover (see below) and
  by the item page's **Fill details from Audible**, which writes only empty
  fields. Its `isbn` is never stored: it is often the print edition's. The
  project names **AudiobookDB** as its successor; that was rejected because it
  needs a per-install API key, and Audible's own API needs the user's Audible
  credentials. Revisit if Audnexus announces a shutdown or AudiobookDB offers
  keyless lookup by ASIN — the client is one module so that swap is one file.

All four pace through `services/outbound.py` like every other shared public host.

**One family of UPC is intercepted above all of that**, by
`services/legacy_book.py`: the pre-Bookland price-point UPC-A a few publishers
shared across a whole price band, where the five-digit supplement beside it —
not the UPC — names the title. Read whole, the supplement yields a small set of
checksum-valid ISBN candidates that go through the ordinary metadata cascade;
`legacy_book_mappings` remembers a confirmed answer, keyed on the **17-digit**
barcode, because the 12 digits alone identify no book. Read without the
supplement, the scan **fails closed**: the router returns a `legacy_incomplete`
card asking the user to type the five digits, and creates no row, spends no
lookup and writes no `scan_log` entry. Failing closed is the whole point — the
retail record behind a shared price-point code describes a disc, so the open
path files a picture book as a DVD (issue #90). Both the `/api/scan` and
`/api/shelf-fill/scan` routes intercept, and the card posts back to whichever
one rendered it, so a resolution inside Shelf Fill keeps its shelf position. A
publisher prefix the module does not recognise is not intercepted at all.

UPCs go to **UPC Item DB** (`services/upcitemdb.py`) for a retail product,
then TMDb (film) or IGDB (game). The endpoint is `config.upc_lookup_url()`,
read at call time and overridable with `SHELF_UPC_LOOKUP_URL`; pacing is keyed
on the URL's *host*, so an override to a local address is unpaced by design.
The E2E suite exercises this leg against a local stub rather than the live
trial API, and the live endpoint is checked separately by `make test-contract`
— see **Testing** below. **Which of the two is decided by
`services/detect.py`, not by the scan form's dropdown** — the product record
is fetched once, above the fork, precisely so detection can read it. The
dropdown is an input to that decision, not an oracle over it.

Two classes of scan are filed under their cleaned retail title with no
metadata request at all, and they are decided by different things. The first
is a resolved media type with **no** metadata provider — a CD, today, and now
reached on `auto` rather than only from the dropdown. The map is
`UPC_METADATA_PROVIDERS` in `routers/items_common.py`, deliberately *not*
`covers.MEDIA_TYPE_PROVIDERS`: that one falls unrecognised types through to
the book cover search, which is a working fallback for covers and a false
claim for metadata. A new `MEDIA_TYPES` member therefore gets the honest
"no provider" answer by default rather than a film search.

The second is decided by the **title**, not the type: a scan whose retail
title names console hardware. `detect._is_hardware_title` requires a member of
`_HARDWARE_TERMS` (console, controller, headset) *conjoined with* a
`_PLATFORM_MARKERS` name or a `_HARDWARE_BRANDS` member, and the conjunction is
what keeps `Console Wars` and `Air Traffic Controller` out — a hardware word
alone is a film title. Such a
scan resolves to `dvd` like any other unrecognised disc, so the provider map
above would happily send it to TMDb; `_scan_upc` declines instead, because the
`search_queries` ladder's shortest rung for `PlayStation 5 Console` is
`PlayStation`, and TMDb answers that with a confident match for an unrelated
film (`G46` — missing enrichment is recoverable, wrong enrichment is not). The
card reports it as `no_lookup`, the one `ENRICH_STATES` member the router
assigns directly rather than projecting from a `ProviderResult`: there is no
provider answer to project, because no provider was asked.

`detect_media_type(barcode_type, hint, title, category)` is pure and offline,
and runs four tiers in confidence order: an ISBN prefix decides the
book family outright (the dropdown only picks *among* book / audiobook /
eBook / comic, which no barcode can distinguish); then platform,
format, medium and audio markers in the **raw** retail title, unless the title
is hardware, in which case none of them run; then a category; then a fallback
whose first arm is the hardware case above.

Tier 2's four arms run in the order **platform → format → medium → audio**,
and every seam is measured rather than chosen. Platform beats format so
`Alice Madness Returns (PC DVD)` is a game. Format beats the two arms below it
because every film title in the probe corpus that carries `CD` is a disc bundle
that also carries a format tag (`Purple Rain [DVD/CD Combo]`, `The Bodyguard
Blu-ray + Soundtrack CD`), so format-first files all three as discs where a
later arm would file a concert Blu-ray as an album. `_AUDIO_MARKERS` is
`["Audio CD", "Compact Disc", "CD"]`, most specific first so the reason names
the fuller tag.

`CD-ROM` is a **medium, not a platform**, and it has its own arm
(`_MEDIUM_MARKERS`) between format and audio for that reason. It is
load-bearing rather than redundant with `PC CD`: `_contains_marker` treats the
hyphen as a word boundary, so the bare `CD` audio marker matches *inside*
`CD-ROM`. A title like `Myst CD-ROM` carries no `PC CD` and no format tag, so
without the token it would fall through to the audio arm and be filed as a
music album — with a confident reason attached, which is worse than the honest
fallback it replaced. It also removes those titles from the film ladder
entirely, closing a live `G46` rung
(`search_queries("Command & Conquer Red Alert (PC CD-ROM)")` descends to
`Command`).

It sits **below** format, unlike the platform table, because a platform token
is allowed to beat a format tag and a medium token is not: a film bundle can
carry both (`Terminator 2 [DVD] (includes bonus CD-ROM)`), and while `CD-ROM`
sat in `_PLATFORM_MARKERS` such a row filed as a video game ahead of its own
`[DVD]`.

The same predicate gates **all four** of tier 2's arms, not just the platform
loop it was first written beside. `_match_title_markers` returns nothing at all
for a hardware title — its first statement is the guard — so no format, medium
or audio word on that title can decide, and the hardware arm above answers.
Tier 3's two medium-naming categories still outrank it, which is deliberate: a
genuine `Software > Video Game Software` or `Music CDs` category is a real
detection about a mis-shelved accessory, and re-deciding tier 3 is a different
question. `G68` is why the guard is the function's first statement rather than
a wrapper somewhere inside it: an arm added below inherits the guard, and no
arm can be added above it. The failure that closed was concrete — with only the
platform loop guarded, `PlayStation 5 Wireless Headset CD-ROM` matched the
medium arm, filed as `video_game`, and reached **IGDB**, because `_scan_upc`
forks on the type before it ever reads the hardware signal. A guard that skips
one branch of a decision it exists to skip entirely is a hole waiting for the
next branch.

Tier 3 admits exactly two categories, and both name the medium itself rather
than a shelf: `Software > Video Game Software` decides `video_game`, and
`Media > … > Music CDs` decides `cd`. Neither prohibition below is breached —
no category decides `dvd`, and neither of these names a platform. The music-CD
arm decides alone deliberately: `Born in the USA` carries no title tag at all
and is 1 of the 6 observed CD records, so a confirmatory rule would miss it for
no gain against a category with zero measured false positives.

Two prohibitions are load-bearing and written into the module beside the
marker table: **no category ever decides `dvd`** (discs categorise as
`Electronics > Video > Televisions`), and **no category naming a platform
ever decides `video_game`** (`Electronics > Video Game Consoles` carried both
a cartridge and a console in the same sample). The tier-4 fallback returns a
`MEDIA_TYPES` member unconditionally — recognised hardware and then a
deliberate non-book choice stand, anything else lands on `dvd` — so `auto`
never reaches a row. It returns a `Detection`, not a bare pair: `media_type`,
the card's `reason`, and a `signal` (`detected` / `hinted` / `hardware` /
`none`) saying how much the verdict is worth. The hardware arm sits **above**
the hint branch deliberately — a dropdown choice asserts what the item is, not
that a film search on a title containing "Console" will match — and below the
category tier, because a genuine `Software > Video Game Software` category is
a real detection. It reads the
raw title, never a `search_queries` rung: the ladder strips exactly the
markers tier 2 matches on.

The resolved `media_type` — like every other value an item row carries — is
checked once, at the save layer: `item_write.validate_item_fields()` refuses
an unknown media type on every insert and on every user-facing update, CSV
and archive import included (see "Writing items" below). Routes keep no copy
of that check. `items_common.is_valid_media_type()` survives only as the
`auto` guard on the two boundaries that do provider work *before* the
insert, `/api/title-search` and `/api/books/add`: `auto` is a scan-form
option, never a stored type, and a lookup must not be paid for on its
behalf.

A retail title is not a search query —
`Goodfellas [DVD]  Feature Thriller Drama …` matches nothing — so the same
module normalises it (format tags, platform suffixes, edition noise) and
builds a short **ladder** of progressively shorter queries, tried in order
until a provider answers. Only the film path climbs that ladder. The game path
sends at most two queries (`upcitemdb.game_queries`: the title field, and the
field with brand, platform and "game" words removed) and no shortened rung. It
asks IGDB for up to ten candidates per query, filtered by platform alone when
the user chose an IGDB platform (`title_lookup.game_attempts`, with no
unfiltered fallback — the title check cannot tell two platforms' same-named
games apart), and accepts
only a candidate whose whole title agrees with the barcode's
(`title_match.game_title_agrees`). When none agrees it files the game
title-only under the title field. "First hit wins" therefore no longer holds
on the game path: the first *agreeing* candidate wins.
TMDb accepts either credential type: a 32-hex v3 API Key authenticates as a
query parameter, anything else as a Bearer token, decided in one helper that
the Settings key test shares. A credential rejection is distinguishable from
an empty result set, and files the item title-only rather than silently. On both paths the
ladder stops at the first rung that reports a rejection, a rate limit or a
transport failure instead of trying a shorter query — the same credential
cannot answer differently on a shorter phrasing of the same request, and a
host that just timed out costs another round trip per retry.

**Covers** (`services/covers.py`) cascade: Open Library → Hardcover → DNB →
Amazon → Google Books → PORBASE (Portuguese ISBNs only, last resort) → IGDB, with manual upload, a pasted image URL
(`services/manual_cover.py`) and a search picker. Game
and film artwork does not run the cascade — IGDB and TMDb each supply one URL
with the metadata, downloaded directly through the same allow-list and
post-redirect re-check. **Every cover byte is written by `covers.store_cover`**:
it refuses a name other than `<item id>.jpg` or `preview_<isbn13>.jpg`, a body
under the floor or over `MAX_COVER_SIZE`, and anything without image magic
bytes, and writes through a temp file and `os.replace`, so a half-written
file is never served. Every download — the provider cascade, the scan
preview and the Audiobookshelf sync — reads through `outbound.fetch_capped`,
which stops the read once the body passes the cap instead of buffering it
first. Every `cover_path` write goes through `covers.set_item_cover`, except
the remove route; its required `touch` says whether the write stamps
`updated_at` — a user's cover verb does, a sync or add flow does not — and
Cover Review's queue order depends on that. (`tests/test_cover_single_writer.py`
and `tests/test_item_write.py` pin both funnels.) Misses are retried by a background **cover queue**
(`services/cover_queue.py`). For an **audiobook with an ASIN**,
`resolve_missing_cover` asks Audnexus for the Audible edition's cover after
any caller hint and **before** the ISBN chain, so the queue, the startup
requeue, the admin sweep and per-item retry all reach it; an Audible import
row that misses there stops (`skip_title_search`) rather than taking a print
edition's cover. With a LibraryThing token saved,
`resolve_missing_cover` tries one more step after the cascade misses: a
verified English related edition (`services/librarything.py`, thingISBN →
Open Library / Google Books), recording that edition's ISBN and language
with the cover.

The **picker is a separate, human-driven path** and dispatches on the item's
media type (`covers.search_covers`): `dvd` → TMDb's poster set for the film,
`video_game` → IGDB cover art and artwork, and everything else — including an
unrecognised `media_type`, which the schema does not constrain — → book cover
search over Google Books and Open Library. The book search asks both sources
for the item's exact ISBN edition first. It accepts a Google result only when
its identifiers match and an Open Library result only when the ISBN endpoint's
edition identifiers match; otherwise it offers title matches labelled
"Check edition" for a person to inspect. An Open Library exact match is
followed by **one** paced `works/{key}/editions.json` call for the same work's
other editions, offered after the exact tile as "Check edition" tiles with a
`year · publisher · language` label; a failure there leaves the exact result
standing rather than demoting it. Every Open Library tile URL is CoverID-keyed
(`/b/id/…`), never ISBN-keyed, because tiles hotlink unpaced from the browser.
A custom picker query skips the stored ISBN and the stored author so the user
can look for an alternate edition. With a LibraryThing token, the English
related-edition tiles are appended, and the merged gallery is deduped by URL.
Here TMDb and IGDB supply *galleries* rather than the single URL the unattended cascade takes,
and the two must not be conflated: the cascade is untouched by the picker's
dispatch. `MEDIA_TYPE_PROVIDERS` and `CREDENTIAL_KEYS` in `covers.py` are the
one declaration of which media type reaches which service and what credential
it needs; the routes derive their "provider not configured" message from
`required_credentials()` rather than keeping a second list.

**A pasted cover URL skips the provider allow-list, deliberately**
(`services/manual_cover.py`, added 0.35.0). The host is user-supplied, so there
is no allow-list entry to match; what it needs instead is SSRF containment,
which the provider clients have no reason to carry. It still calls
`outbound.acquire` per hop, which returns at once for a host with no configured
interval, so a paste is paced only when it happens to hit a paced provider host. It resolves the hostname itself off
the event loop, requires **every** returned address to be globally routable —
a mixed public/private answer is rejected outright rather than filtered, which
is what closes DNS rebinding — then pins the validated IP for the connection
while keeping the original hostname for the Host header and SNI. Redirects are
followed by hand, at most five, each hop re-resolved and re-validated as a
fresh target. HTTPS only; embedded credentials rejected; the size cap is
enforced twice, against `Content-Length` and again while streaming; and the
bytes must pass the same magic-byte sniff as an upload. Every failure returns
the same `None` and the same user-facing message, so the route cannot be used
as a probe of what is reachable from the server. Every provider
returns URL strings only — nothing fetches an image — so each candidate still
reaches `_download`'s post-redirect allow-list re-check when the user picks it.

`search_covers` returns a `ProviderResult` whose payload is the candidate
list, so the picker projects the provider's own outcome through the same
`scan_outcome.not_found_status` the scan card uses — one vocabulary across
both surfaces. The review queue's card renders the picker before any search,
with an empty query, and says so rather than reporting a miss. After a search,
the route renders three things in precedence order: the
unconfigured-provider note first (nothing was asked, so there is no outcome to
report), then the actionable state, then the generic "No covers found" line,
which now means only that the provider answered and had nothing. A `found`
result with an **empty** payload is that genuine miss and is not an error. The
book branch combines the two source outcomes: if neither supplies a candidate,
a rejected key, rate limit or transport failure reaches the picker rather
than being shown as a genuine miss.

### Scan outcomes

**A scan that resolves to a copy acts on that copy; one that resolves to an
item acts on the item or reports.** `app/services/barcode_resolve.resolve` is
the one resolver for every existing-item mode: an exact copy-barcode match
first (physical tables, so a trashed copy or a copy of a trashed item is still
found and reported), then the ISBN and UPC reads. Its result is the item row
plus `copy_id`, `copy_number`, `copy_location_id`, `copy_location_name` and
`copy_in_trash`, all empty unless a copy barcode matched. Inventory and Move
relocate that copy alone (and clear its `missing_since` mark), Lookup names it, Add and Wishlist report the
existing item before any provider lookup, and Lend, Return and Quick Rate act
on the item. No scan status was added for copies: the existing cards carry the
copy in their `data-scan-detail` text, and a trashed copy of a live item uses
the `in_trash` card with a Trash link in place of the item-restore form.

The scan-result card is the single source of a scan's outcome, and the
**client** is the sole owner of the toast that reports it:
`static/js/app.js`'s `clear-scan-input` handler builds the toast through
`scanCardToast` — which classifies the card through `scanCardOutcome` and
assembles the string — and raises exactly one toast, so no `/api/scan`
branch sets an `HX-Trigger`. Two things decide that ownership. The client
raises a toast for every status the card can carry — 15 when issue #45 was
fixed, more since — and is the only side that classifies severity, where the
server side only ever covered six and typed every one of them `success`. The
classification is three explicit lists in `app.js`: `SCAN_OK_STATUSES`,
`SCAN_WARN_STATUSES` and `SCAN_INFO_STATUSES`, read by `scanCardOutcome`;
anything in none of them is an error. **A new status is added to one of those
lists or it is red**, which is not what a card the user must answer should
look like. And the camera path posts by raw
`fetch`, which dispatches no htmx events and reads no response headers, so
a server-owned toast could only ever reach the typed path — half the scan
surface. Seven branches set one anyway, and the typed path duly showed two
toasts for every add, lend, return, move and quick-rate (issue #45).

**The reader consults declared attributes only — it matches no CSS classes.**
A branch that needs the toast to say more than the title adds
`data-scan-detail` to its detail line, the way `moved` and `checked_out`
name the destination and the borrower and `found` names the location; the
error arm's equivalent is `data-scan-error`, which replaces the assembled
string rather than extending it. That last field was the one still read by
class until issue #50: the handler picked its text with
`.text-shelf-error:not(span)`, which also matched the empty
`x-text="copyError"` paragraph inside the `not_found` arm's manual-add form,
so an unresolvable barcode raised a pill with nothing in it. Reading by
class is what makes any paragraph added to a card able to hijack the toast,
which is why nothing here does it any more. `showToast` also floors an empty
message to `Done`, so a blank pill is unreachable from any caller.

That catch-all error arm can also carry a **manual-add offer** — the button
that opens the Scan page's Add by hand panel with the typed text as the
title. It is gated on an `offer_manual` flag that exactly one router branch
sets, the bad-check-digit branch of `/api/scan`, which is also what a *title*
typed into the scan box reaches. It is deliberately not gated on
`status == 'error'`: all four of `manual_add`'s own validation failures
render this same arm, and offering the form the user just failed to submit
would be a loop.

When enrichment does not happen, the card names *which* dead end it hit rather
than collapsing every case into "no match". `services/scan_outcome.py` makes
that decision — one keyword-only function returning a bare state name — and
`fragments/scan_result.html` holds the copy. The split is deliberate: that
card also renders a title that came off a scanned barcode, so a notice
assembled in Python and marked `|safe` would be one interpolation away from
stored XSS. Both UPC branches previously carried their own near-identical
copy of this ladder, which is how the film branch came to make four
distinctions while the game branch made two.

The states. `no_lookup` sits outside the ladder — the router assigns it
directly, for a scan that never reached `enrich_status` at all — and the rest
are in precedence order:

| state | meaning |
|---|---|
| `no_lookup` | no provider was asked, because the title named console hardware. Never returned by `enrich_status`: that is a projection over a provider answer there was never going to be |
| `no_provider` | Shelf has no metadata source for this format. Outranks everything, because it is the only one true *before* any request is made |
| `no_credential` | nothing was asked, because nothing could be |
| `rejected` | the provider refused the configured credential — outranks `quota`, being the one the user can act on |
| `quota` | the provider answered 429; this may not be a genuine miss |
| `offline` | Shelf could not reach the provider at all. Status-less: no HTTP answer came back. Below `quota`, because a refusal the provider *sent* is a stronger statement than one it never answered |
| `unavailable` | the provider answered with a server error (a `transport_failed` record that carries its status). The miss may not be genuine. Below `quota` too |
| `no_match` | the provider was asked and had nothing |

A state with no arm in the template renders nothing rather than raising, so
`ENRICH_STATES` and the template's arms are pinned against each other by a
test. The same `quota` vocabulary appears on the `not_found` card, for an ISBN
whose cascade was starved and for a UPC whose *product* lookup was.

`services/scan_outcome.py`'s `enrich_status` is a **projection** over one
`ProviderResult` (plus a `has_provider` flag), not a reassembly from booleans
the caller had to keep in step — a branch that holds no flags at all can still
call it and get back one of the seven *projected* states above. A
`transport_failed` record answers `offline` (no status) or `unavailable` (a
status) rather than `no_match`. Routers branch on that projected state, not on
the raw record. The scan routers pick the connectivity card *before* this function whenever the product or cascade
lookup was what failed, so what reaches here is an enrichment-leg failure on
an item that was filed anyway. The `offline` arm therefore lives in the
**added** card only — every branch that renders the `not_found` card turns a
status-less transport failure into the connectivity card first, so an arm
there would be copy nothing can produce. `unavailable` is the deliberate
exception: the network is fine, so it reaches the `not_found` card, which
keeps its manual-add form and shows a "may not be a genuine miss" notice with
a **try again** badge. It also has an arm on the added card, in search
notices and in the cover picker. Its sibling
`not_found_status` answers the same projection but suppresses `no_match`,
because a "Not found" card already says that in its own words; `provider_label`
reads the display name straight off the record's `provider` field. Because the
projection needs nothing but the record itself, a rejected Hardcover or
Google Books credential now renders on the book scan path too — on the
"Not found" card, since the ISBN cascade has no further source to fall back
to — the same way a rejected TMDb or IGDB credential already did on the film
and game paths.

Every metadata client answers with a `ProviderResult`
(`app/services/provider_result.py`) instead of raising or returning a bare
value: one of `found`, `no_match`, `no_credential`, `rejected`, `rate_limited`
or `transport_failed`, carrying the provider that answered and the HTTP
status where there is one. This is not only the ISBN and UPC *lookups*: the
three catalog **search** functions (`openlibrary.search_books`,
`tmdb.search_movies`, `igdb.search_games`), `igdb.search_game_art` and
`covers.search_covers` answer the same type, with a **list** payload rather
than a dict (G45 — the outer type is uniform, the inner one is not). IGDB's
search leg classifies 401/403 through its own `_SEARCH_AUTH_STATUSES`, which
deliberately omits the 400 the *token* endpoint uses for a bad client id:
`/games` answers a malformed Apicalypse query with 400, and that is a Shelf
bug rather than a rejected credential. A rejection on that leg also evicts the
cached Twitch token, so the next call re-exchanges instead of re-presenting a
bearer the provider has stopped honouring. `classify_response` turns a raw response the
client did not have to parse into that outcome — an auth status (401/403 for
Hardcover; 400, 401 or 403 for Google Books, which answers a bad key with 400
rather than 401 or 403) outranks a 429, so a status that could be read as
either resolves to the one the user can act on. A 500–599 maps to
`transport_failed` carrying that status, never to `rate_limited`, so a server
error is not read as a spent quota. No client raises for a
rejected credential or a spent quota any more.

Three of the four ISBN sources never enter `outbound.fetch` at all: they call
`outbound.acquire` and issue `client.get` themselves, then run the response
they already hold through `classify_response`. A transport failure — a dead
socket or a timeout — is caught inside the client and returned as
`transport_failed`, the same as any other outcome; no source propagates one,
Open Library included, so `_lookup_metadata` and the *Add by ISBN* path both
call the cascade without a handler and still see every leg's answer. The
connectivity card is rendered whenever the cascade's own outcome is
`transport_failed`, which needs no source to raise — the record already
says so, and a genuinely offline box still reaches it.

Because `_lookup_metadata` wraps no leg in `except Exception` any more, "no
source propagates" has to cover the *parse* as well as the request: an
unreadable body — a proxy page returned as 200, a MARC record shaped in a way
the field mapping did not anticipate — is caught inside the client and
returned as `no_match`, so the cascade falls through to the next source
instead of failing the scan. Open Library's follow-up work and author
requests sit outside that guard on purpose: they run after the edition is
already a hit, so a dead socket there costs fields and leaves the hit
standing, rather than being laundered into "no such book". A failed work
fetch costs both the authors and the description. A failed author request
costs only that author's name — each one is isolated, and the others are
kept.

`provider_result.combine` folds a cascade's legs into the one record a caller
reports: a hit wins outright; otherwise the most actionable failure wins —
`rejected` outranks `rate_limited`, which outranks `transport_failed`, which
outranks `no_match`, which outranks `no_credential` (a leg that was never
asked should not speak over one that was asked and refused) — and the winner
is returned **as it stands**, keeping the leg's own provider so the card can
name the credential that was refused. The ISBN cascade, the UPC product
lookup and the TMDb/IGDB query ladder above all resolve through it.
When an ISBN lookup finds nothing, `scan_outcome.cascade_log` formats the one
server-log line `No metadata for ISBN <isbn>: provider=outcome(status), …`. It
logs at WARNING if any source failed to answer and at INFO if every source was
a genuine miss, so an outage is not buried under ordinary misses. It carries
ids, outcomes and statuses only.

**Outbound pacing** (`services/outbound.py`, limits in `config.py`): every
external host has a minimum interval matching its published rate limit,
with retry on transient failures. This is what lets a 200-book session not
get throttled. `api.audnex.us` runs at 1 req/s (it reports 300 per minute;
its self-hosted README documents 100). The daily release-radar pass rides the same
`api.hardcover.app` interval as every other Hardcover call. Retries honour a server's `Retry-After` up to a fixed ceiling
(`RETRY_AFTER_MAX`, 30s); a stated wait beyond that ends the attempt and
returns the response at once, on the reasoning that a server asking for an
hour is reporting a spent quota rather than a blip — a 403 from Open Library
is treated the same way.

`RETRY_AFTER_MAX` and `outbound.is_rate_limited` answer two different
questions and are deliberately not the same test. The ceiling asks "is another
attempt worth making?"; the predicate asks "should the user be told to come
back later?" `RATE_LIMIT_STATUSES` is therefore a strict subset of
`RETRY_STATUSES` — 502/503/504 are gateway and outage failures, and a card
saying "rate-limited, try again shortly" for a provider outage sends the user
to do the wrong thing.

## Photo Intake

`routers/intake.py` + `services/vision.py` + `services/tiling.py`. The client
reports image dimensions → `/api/intake/plan` decides whether the photo
exceeds the provider's ingest cap and offers tiling with a cost estimate, or
— when it doesn't — whether the photo is low-resolution (long edge under
`LOW_RES_LONG_EDGE`, `config.py`) and returns a `low_res` advisory flag
instead; the two are mutually exclusive by construction. Provider knowledge
stays server-side (a stated invariant of the endpoint), so the UI only
renders the flags it's handed, never computes them → the as-is upload is
resized in the browser to the plan's preview size before `/analyze` (the
tiled path still crops at full resolution), so the model receives the
preview's resample, JPEG-encoded →
`/api/intake/analyze` sends the image(s) to the configured backend
(Anthropic, OpenAI-compatible, Ollama — one interface, three adapters),
logging each part's filename, MIME type and byte size → tile results are
merged and de-duplicated → the user edits → `/confirm` validates the target
location first (`services/write_targets.py`, shared with any writer that
takes a location id — a stale id is refused before settings, providers or
inserts are touched, never surfaced as a foreign-key failure), then runs each
row through the metadata pipeline. Photos are never stored.

What that pipeline is depends on the row's media type. The book family goes to
Open Library on title and author and is handed to the cover queue. A row typed
DVD or Video Game goes instead through `services/title_lookup.py`, the
media-typed metadata adapter, to TMDb or IGDB — asked for a single result, and
trusted only when `title_match.titles_match_exactly` accepts it. That guard is
deliberately stricter than the book path's `titles_agree`, which strips a
`": subtitle"` tail and would therefore accept *Dune* for *Dune: Part Two*.
A row whose lookup was declined is reported as such, distinctly from one that
was never eligible. Anything else (a CD, for want of a music provider) is
filed title-only with no outbound request at all.

**Invariant: non-book rows are enriched by a direct provider lookup and a
direct cover download, and they bypass the cover queue by design.** The queue's
`resolve_missing_cover` falls back to a title search, which accepts the first
Open Library hit for an item with no authors and then stores the ISBN it found
— that once wrote a novel's cover *and* its ISBN onto a cover-less DVD row.
`cover_queue.COVER_REQUEUE_MEDIA_TYPES` is what keeps non-book rows out, and
widening it is the mistake this invariant exists to prevent; the disc and game
covers are fetched straight through `covers._download_to_item` instead.

**The terminal stage: the cover review queue** (`app/routers/cover_review.py`
for the page and the reads, `cover_review_actions.py` for the four writes:
pick, upload, paste a URL, dismiss). Each answers with the next card, never a
redirect. A pasted URL goes through `manual_cover`, not the provider allow-list
a pick uses — the allow-list would refuse every host a person pastes (#210).
Everything the automatic stages cannot or must not touch ends here, and this is
the one stage whose predicate is **unfiltered by media type**:

```sql
WHERE cover_path IS NULL AND cover_review_dismissed = 0
```

That is legal precisely because it is the stage where a *human* decides. The
rows are rendered for a person who picks from `covers.search_covers`, which
dispatches by media type; **nothing in either module reaches
`resolve_missing_cover` or `_search_isbn_for_item`**, which is the property the
invariant above actually cares about, and it is enforced by a test over the
modules' own source plus a database-level pin that picking a cover for an
ISBN-less DVD leaves `isbn` NULL. Adding an automatic retry to this page would
reintroduce the defect the invariant exists to prevent, with a wider blast
radius than the original.

`items.cover_review_dismissed` (migration 32) is the durable half.
`cover_queue.py` is deliberately in-memory and its docstring delegates per-item
cover state here. Three readers honour the flag — the queue's own predicate,
`cover_queue.requeue_recent_missing` (so a boot does not override a human), and
the Settings/Home cover-less counts. The two bulk Retry Missing Covers sweeps
deliberately do **not**, because with no un-dismiss control in the UI they are
the only way an accidental dismissal returns. `items_covers.cover_remove`
clears the flag, which is the intended route back.

Advancing through the queue is a **keyset seek** over `(updated_at DESC,
id DESC)`, and each action captures its ordering key *before* writing: setting
a cover bumps `updated_at`, so a key read afterwards would return the head of
the queue and walk the reviewer backwards.

## Background tasks

Started in the app lifespan, each polling every 5 minutes and reading its
schedule from `settings`: Audiobookshelf sync, Hardcover reading-status
sync, overdue-loan reminder digest (ntfy / webhook via `services/notify.py`),
the wishlist price-alert pass (`services/price_alerts.py`), the release-radar
pass (`services/release_radar.py`), plus the cover queue worker. All are plain `asyncio` tasks in the one
process. Each scheduled pass runs its body once per household (see
*Households*) — the Hardcover pass once per user, then per household — except
the Audiobookshelf sync, which runs once per pass. Its source is one instance-wide ABS server, and each
ABS library belongs in exactly one household, so a loop would copy every
library into every household. `sync()` instead groups the included
libraries by target household (`library_targets`; a library mapped to a
household that no longer exists is skipped and counted as an error) and
writes each group inside `household_scope(hid)`. A pass whose sync raises or
returns an `{"error": …}` result writes no `abs_last_sync` stamp, so an
unreachable ABS server is retried at the next poll. The sync is idempotent per item — an unchanged item
is neither rewritten nor re-covered, and a same-format ISBN already present
is adopted rather than inserted — and isolated per library, so one library's
timeout is reported for that library and the rest still run.

Each of the five scheduled jobs checks its feature flag (`abs_sync`,
`hardcover`, `lending`, `price_alerts`, `release_radar` — which also needs
`hardcover`) at the top of every pass. A disabled
job skips the pass without calling its service and without writing its
`abs_last_sync` / `hc_last_sync` / `loan_reminder_last_sent` /
`price_alert_last_run` / `release_radar_last_run` stamp, so
re-enabling does not pretend a sync ran. The loop never exits: turning the
feature back on resumes it at the next five-minute wake, with no restart. The
cover queue is core and has no flag.

**Two passes follow people, not libraries** (Households 2b).

- **Hardcover sync** (`_hardcover_sync_pass` in `app/main.py`). The schedule,
  `hc_sync_interval`, stays instance-wide. The pass lists every user with an
  effective token (`user_settings.hardcover_sync_users`): their own saved
  `hardcover_token`, or, for the lowest-id server admin only and while they
  have saved none, the instance token (`settings.hardcover_token` or
  `HARDCOVER_TOKEN`). The stand-in is one fixed person and never passes to a
  second admin. Each user due against their own `user_settings.hc_last_sync`
  is synced in every household they belong to, any role, each on a
  connection opened inside `household_scope(hid)` and `user_scope(uid)`, so
  the statuses land on that user's rows. Their stamp is written once one
  household succeeds. The instance token otherwise serves metadata only:
  lookups, series, synopses, Discover and the release radar.
- **Loan reminders** (`check_loan_reminders`). Overdue loans are read per
  household, then routed by `checkouts.lent_by`: a loan goes to its lender's
  own digest when the lender has a saved `notify_url` and is still an owner or
  member of the loan's library; every other loan goes to the server-wide
  digest. Each loan is in exactly one digest. Each lender has their own
  24-hour stamp (`user_settings.loan_reminder_last_sent`); a lender inside it
  gets nothing, and their loans do not fall through to the server-wide digest,
  whose own stamp throttles only the server-wide send. The price-alert and
  release-radar digests still go to the server-wide URL only.

The price-alert pass runs at most once a day. It selects live, wishlisted,
ISBN-bearing items (`items_live` + `lists.WISHLISTED_SQL`) ordered by their
newest `price_history` row, never-observed first, and takes the first
`price_alert_nightly_cap`. That ordering is the round-robin: no cursor, it
survives restarts, and a newly wishlisted book jumps the queue. Each lookup
**bypasses the ISBNdb cache read** (`lookup_price(..., use_cache=False)`) —
valuation keeps a year-long cache, which would have the watcher re-read the
same price for a year — but still writes a fresh answer back, so valuation
sees it. Only an *answer* is cached: a 200, or a 404 for a book ISBNdb does
not have. A refused key, a rate limit, a 5xx or a timeout leaves the cache
alone — an entry written for it would be trusted for a year and would
overwrite a good price valuation had cached. Pacing is unchanged: every
request goes through `outbound.acquire`.
A lookup that returns no price is recorded as a `NULL` row, so a title ISBNdb
cannot price moves to the back of the queue instead of holding a slot every
night. A lookup ISBNdb did not answer (`lookup_price(..., raise_on_failure=True)`
raises `LookupFailed`) records **no** row, so the book keeps its place; it is
counted, a 401 or 403 ends the pass (every further lookup would be refused),
and the pass logs a warning and stores `price_alert_last_summary`, which the
Settings block shows beside the last-run time. Unlike the loan digest, the pass writes its stamp whether or not the
digest was delivered: the expensive part is the lookups, not the send.
A feature with no flag row reads as on, so migration 41 writes
`feature.price_alerts = '0'` on upgrade wherever `feature.valuation` is `'0'`:
an install on Standard or Minimal does not wake up spending its ISBNdb key.
`SHELF_DISABLE_PRICE_ALERTS` keeps the loop from starting, which the test
suites rely on to stay offline.

The **release-radar pass** has the same silhouette and runs at most once a
day. A `release_watches` row is one watched series, keyed by name
(`COLLATE NOCASE`, unique within the household, like `series_meta`); the series rename route carries
the watch to the new name and disband deletes it. The pass selects watches
whose series still has a live item, never-checked first and then oldest
`checked_at`, up to `release_radar_cap`, and asks Hardcover for each one's
books with `get_series_upcoming` — a sibling of the completeness query that
keeps announced volumes (the 1% readers floor applies only to books already
out) and returns a `ProviderResult`. `no_match` marks the watch `not_found`;
a transport failure records nothing, so the watch keeps its place;
`rejected`, `rate_limited` or `no_credential` end the pass. Each book dated
within the last 30 days or later (or undated, with this year's or a later
release year) and not already owned or wishlisted — by `hardcover_book_id`
anywhere, or by casefolded title in the series — is upserted into
`upcoming_releases` (`UNIQUE (watch_id, hc_book_id)`, `ON DELETE CASCADE` from
the watch). The upsert never touches `notified_at`, `reminded_at` or
`dismissed`, so a date slip does not re-announce and a dismissal survives. One
digest lists rows never announced and already-announced rows due within seven
days; the stamps are written only when the send succeeds, or when no
notification URL is set. Rows dated more than 60 days ago are pruned. The
stamp and `release_radar_last_summary` are written whenever the pass returns,
including after a refused token, so a bad token costs one call a day.
Migration 51 writes `feature.release_radar = '0'` on upgrade wherever
`feature.hardcover` is `'0'`. `SHELF_DISABLE_RELEASE_RADAR` keeps the loop
from starting. Neither table is in the portable archive (G147): a restore
from an archive starts with no watches.

## Self-hosted library sync

Audiobookshelf, **RomM** (digital games) and **Komga** (digital comics and
manga) are the same shape of integration: a server the user runs themselves,
holding digital copies of things Shelf catalogues physically. Audiobookshelf is
the one of the three that polls; **RomM and Komga sync only when asked**, so
neither adds a task to the lifespan. Credentials go in `settings` encrypted like
every other secret.

All three call their server directly rather than through
`services/outbound.py`, and that is the rule rather than an oversight: outbound
pacing exists to be a good citizen on *shared public* metadata and cover hosts.
A server the user owns is theirs to rate-limit, and pacing it would only slow
their own sync.

**Provider identity lives in a side table whose primary key is the provider's
own id** — `romm_records(romm_id, item_id, platform_id)` and
`komga_records(komga_id, item_id, library_id, series_id, kind)`. That is what
makes a re-sync update its row instead of inserting a second one, and the
`ON DELETE CASCADE` from `items` drops the record with the item. Two refusals are
stated rather than incidental:

- **RomM does not match onto an existing physical game** by title and platform.
  Doing so would silently convert a cartridge row into a service-backed one, so
  it inserts its own row and leaves the connection to the user, through
  `item_links`.
- **Audiobookshelf records the ASIN** it already receives, into
  `items.asin` and never into `isbn`. A sync writes it only when ABS sends a
  valid one, so an ASIN stamped by hand or by an Audible import survives a
  sync that sends none. It is not a sync matching key: `abs_id` matches
  first, then ISBN.
- **Komga's library kind is held apart from `items.media_type`** — that is what
  `komga_records.kind` (`comic` or `manga`, checked in the schema) is for.
  Changing a library's kind on the Komga side must not reclassify an item the
  user catalogued by hand.

## Frontend

`static/js/page-launcher.js` enhances the signed-in shell with a native modal
page launcher. It reads only rendered navigation markers and validates each
key against an exact same-origin, mount-prefixed page allowlist. It never
rebuilds visibility policy or admits actions/API/token/logout destinations.
Filtering is local text-only, with no requests, storage or typed-URL execution.
Native links/Tab/Escape and guarded arrows/Enter preserve keyboard navigation;
closing returns focus. Editable fields, composition, handled events and modified
browser shortcuts are left alone. Without JavaScript the launcher button is
hidden and ordinary navigation is unchanged.

**Every URL Shelf emits carries the base path; every path it receives is
prefix-free.** With `SHELF_BASE_PATH` unset the prefix is the empty string and
output is unchanged. Three emitters, one rule each: templates write
`{{ base_path }}/…` (a Jinja global); scripts call `shelfUrl('/…')` from
`static/js/shelf-url.js`, which reads `<meta name="shelf-base">` at call time
and loads before `component-load-guard.js`; response headers are prefixed by
the outermost request-path stage. Server-supplied path variables (`tab.path`,
`load_more_url`, `scan_action`) stay prefix-free because they are also
compared with inbound paths, and the template prepends the prefix.
`make check-base-path` (in `checks-fast`) fails on a root-relative literal in
a template or script. The service worker resolves every URL against its own
registration scope and the manifest's URLs are relative to the manifest, so
both are correct at any prefix; the worker's `activate` deletes only its own
`shelf-store-*` caches, because under a sub-path the origin is shared.

**The UI is translated with gettext.** English is the source language: every
msgid is the English text and `en` has no catalog, so an unmarked or
untranslated string renders as written. Templates mark text with
`{{ _('...') }}` (Jinja's `i18n` extension, newstyle, so output is autoescaped
and `%(name)s` is formatted for you: a literal percent sign is written `%%`
even with no variables, which `make check-i18n` enforces) and plurals with
`{% trans count=n %}...{% pluralize %}...{% endtrans %}`. Python marks route
messages with `i18n.gettext(...)` (never a `_` alias: many routes take a
`_=Depends(...)` parameter that would shadow it), and registry strings
rendered elsewhere with `N_()`, translating them at the render site
(`{{ _(tab.label) }}`). JS uses `t('...')` from `static/js/app.js`, which
reads the `js` domain from base.html's `#i18n-catalog` JSON block, the same
CSP-safe pattern as Browse's filter config. Catalogs live in
`app/locales/<lang>/LC_MESSAGES/{messages,js}.po`; the compiled `.mo` files
are committed so the image needs no Babel. They are **generated output**: CI's
`restamp` job recompiles them on `main`, and a pull request that carries one is
refused, like `app.css`. `make i18n` extracts and compiles. `make check-i18n`
fails when a marked string is missing from a `.po`, and when a `.mo` is stale,
except on a pull-request build, where a stale `.mo` is only reported. The `.po`
files are also written by Weblate, which proposes community translations as
pull requests, so the writer keeps a catalog's header as found and never
rewrites a `.po` on compile. Each user picks a language on the Account page (any role);
"Automatic" stores NULL and follows the browser, and a browser that names
no language Shelf has falls to `SHELF_DEFAULT_LANGUAGE` (else English).

Jinja2 templates; HTMX for partial updates (Browse pagination, filter
counts via out-of-band swaps, scan results); Alpine.js **CSP build** for
client state (scan modes, selection bars, settings cards) — expressions
must be simple, which is why the lint exists. Tailwind compiled locally to
`static/css/app.css` and committed. Camera scanning uses a shared engine
(`static/js/scanner-engine.js`) choosing ZXing on iOS Safari and on
desktops (a fine, hovering primary pointer: a webcam, which html5-qrcode's
default resolution and small qrbox read poorly) and html5-qrcode on other
touch devices.

**A click- or submit-triggered htmx control is guarded by default.** A
delegated listener in `static/js/app.js` marks the control that issued a
request `aria-busy` (a spinner in CSS) and disables it — a form's submitter,
not the whole form — until `htmx:afterRequest`, which fires on success,
error, abort and timeout alike. It never disables a text input (a
search-as-you-type box is only marked), never re-enables a control it did
not disable, and ignores a request a form listener cancelled, which gets no
`afterRequest`. What it disabled is keyed on the request's `xhr`, not the
element, because htmx rewrites `detail.elt` between events. It works
alongside `hx-disabled-elt` rather than deferring to it. So a new htmx
button needs no attribute to be guarded, and an Alpine control can opt into
the same look with `:aria-busy`. The 2px bar at the top of the viewport
remains for requests no control started (lazy loaders, polling,
`htmx.ajax`).

**`GET /api/tags` is the one source for every tag datalist** on the add
surfaces (Scan, Shelf Fill, Photo Intake). `static/js/tag-suggest.js` — a
plain script, not an Alpine component — fetches it once per page, fills the
input's `<datalist>` filtered by the media-type select the input names in
`data-type-source`, re-filters on a type change without refetching, and keeps
the field's value in `localStorage` under the input's `data-storage-key`. The
field carries no `x-model`, so every reader — htmx, `FormData`, the catalog
results' `.tags-sync` mirror in `app.js` — reads the DOM value. The item
page's tag chips still server-render their own list.

**Images are made on a `<canvas>` in the browser; the server renders no
raster images.** Photo Intake does it twice: `static/js/intake-capture.js`
grabs a webcam frame, and `static/js/intake.js` resizes and crops the photo
before `/api/intake/analyze`. `static/js/wrapup.js` draws the
Stats wrap-up (`GET /stats/wrapup`, gated by the `stats` feature): the route
renders the period's numbers and up to 24 cover tiles as `data-*` attributes
from `app/services/wrapups.py`, and the script draws them at 1080 × 1350 and
hands the `toBlob` PNG to a download link and, where `navigator.canShare`
accepts files, the Web Share API. It is a plain script, not an Alpine component,
and it makes no request beyond the font and the covers. **The canvas must stay
untainted**: covers are same-origin `/covers/` files (sent with the session
cookie, as `/covers/` needs one), and the script skips any
cover whose URL is not same-origin, because one foreign image makes `toBlob`
throw. A cover that fails to load becomes a titled placeholder tile rather than
a failed export. The wrap-up also brings **the only vendored font**, Inter 4.1
(OFL), unmodified from the upstream release as `static/vendor/inter-4.1-*`.
The files sit flat in `static/vendor/` because `tests/test_vendor_integrity.py`
hashes only that folder's top level, so each one has its `HASHES` line. The script
loads them with the `FontFace` API (`font-src 'self'`) and draws only after they
resolve, so the image is the same on every device. The pages' own CSS still uses
the system font stack. The server-side renderers (Pillow, SVG) were rejected: a
Pillow renderer puts an image decoder in the app process, and the major social
platforms do not accept an SVG upload.

**The script load order is a stated invariant, and `make check-alpine`
enforces it.** Eight files under `static/js/` register Alpine components; every
one of them is a **classic** script, and Alpine's own tag is the only one that
carries `defer`. That is not an accident of authorship. Deferred scripts run
after parsing, so a registering script given `defer` or `async` would execute
*after* Alpine had already fired `alpine:init` — and because the CSP build
resolves `x-data="name"` against the `Alpine.data` registry with no global
fallback, every binding in that component's root would then throw
`Undefined variable`. One lost script, a page of errors, and nothing to say
which. The lint asserts three things: no registering script is deferred or
async, Alpine's tag comes after every registering script in the same `<head>`,
and `static/js/component-load-guard.js` comes before every one of them.

**A component script that does not execute now announces itself.** The guard is
loaded first in both shells (`base.html` and the standalone `setup.html`),
records every registration by wrapping `Alpine.data` from the first
`alpine:init` listener, then reconciles the live `[x-data]` roots against what
it recorded — for the whole document at `alpine:initialized`, and for the swap
target on `htmx:afterSwap`, since `hcResultCard` has no root on any page
until HTMX delivers one. `manualAddForm` was in that position too until the
Scan page's Add by hand panel gave it a page-load root, so it is now caught by
the `alpine:initialized` pass there; the `htmx:afterSwap` pass still covers the
instance every `not_found` scan card brings with it. What it
cannot resolve becomes **one `console.error` per lost script**, naming the file
and — for the four components it probes (`browsePage`, `scanPage`,
`intakePage`, `coverDrop`) — whether that script executed at all. It can name a
file only for a component listed in its `SCRIPTS` map, so `make check-alpine`
fails on any `Alpine.data()` registration missing from that map or filed under
the wrong script. The reader gets one
toast asking them to reload; a reload almost always fixes it, because the
failure is per-navigation. It is deliberately its own file: a guard inside
`components.js` could not report the loss of `components.js`, which on
`setup.html` is the entire page.

**Browse's filter set is declared in `app/browse_filters.py`.** The saved
`romm_platform` provider-ID facet uses an `EXISTS`
attachment check; option counts use distinct live catalogue items, not ROM
files. Local platform names are always qualified by provider ID. The control
appears when live attachments exist or a selection is active (and RomM is
enabled); stale IDs remain selected with zero results. Disabling the feature
hides the control but does not broaden an explicitly supplied filter. The
registry also exposes this scalar filter to `/api/v1/items`. It performs no
provider request or connection-setting lookup and claims no remote availability.

Each filter
states its SQL condition, its querystring behaviour and how it presents in the
UI; the rest derives. The templates' `hx-include` lists come from a
`filter_includes()` Jinja global; **both** routes that render the filters —
`/api/search` in `app/routers/items.py` and the `/browse` page load in
`app/routers/pages.py` — read their values with
`values_from(request.query_params)`, build their WHERE with `build_where`, and
declare no filter parameters of their own; and `browse.js` reads the same
declaration out of a `type="application/json"` block.

Browse grid captions use the read-only `card_credits.for_items` projection to batch-resolve one visible
creator link per displayed item, outside the title/cover anchor. The item keeps
its own credit spelling and full original text; absent/stale identities remain
plain text. This HTML-only context is shared by initial and HTMX rendering,
not added to the versioned API's item DTO or the author parsing rules.
The reader does not import `author_index`: its write-funnel import boundary and
the tests enforcing it remain unchanged.
The initial page has a `noscript` native-link fallback outside Alpine's inert
grid templates. Its no-JS-only stylesheet hides the interactive controls so
uninitialized dropdowns cannot cover those links. HTMX fragments contain no
duplicate fallback or hidden focusable creator links.

**The creator field's label is declared the same way**, in `app/config.py`:
`CREATOR_LABELS` maps a media type to what its `items.authors` column is
called on screen — Developer for a video game, Director for a disc, Artist for
the music formats — and `creator_label()` falls back to `Author(s)` for
everything else. The music entries are derived from `MUSIC_MEDIA_TYPES` rather
than retyped, so a fifth music format inherits the label by existing. Both the
map and the lookup are registered as Jinja globals (`app/main.py:428-429`), so
neither of the two routes that render the manual-add fragment carries a context
key for it; one column with several names is a labelling fact, not a schema
one, which is why it lives in config beside the media types rather than in the
write funnel.

Every dropdown's counts are **cross-filtered** — a dropdown's count group is
the where-clause with its own filter removed, via
`build_where(values, exclude=...)`, so the number beside an option says what
selecting it would yield. Both routes get them from one helper,
`browse_counts.filter_counts`, which is what stops the page load and the first
HTMX swap disagreeing (issue #37: `/browse` used to count globally, so the
numbers changed the moment any filter was touched). Only `/api/search` sets
`render_oob_counts`, so only its fragment emits the out-of-band copies of the
`<select>`s — the initial page render must not, or the ids would duplicate.

One invariant is worth stating because it is easy to undo: a filter marked
`in_url=False` is left out of the load-more querystring as well as the address
bar. `view` is the only one, and it is client-owned — `localStorage` is its
authoritative store. The load-more URL is built once, server-side, when page 1
renders, so a copy of `view` in it would be stale the moment the reader toggles
grid/list; the sentinel's `hx-include="[name='view']"` reads the live hidden
input instead. Emitting both put the name on the wire twice and made the
outcome depend on htmx appending included parameters last and Starlette
returning the last duplicate.

A second invariant, for the same reason: a filter value that will not cast to
the type its column needs contributes a condition that matches **no** row, not
*no condition at all*. Returning nothing from a condition builder is how the
tri-state and presentation-only filters say "I do not narrow anything", so
reusing it for an unusable value would render the whole collection under a
filter chip claiming the view was narrowed. Because both routes build their
WHERE clause here, the guard covers both at once — and because the cast is
range-checked as well as exception-guarded, an id too large for SQLite's signed
64-bit INTEGER is caught here rather than surfacing from the driver two layers
out, where a Python int's arbitrary precision means the cast itself succeeds.

**Multiple media types** use the separate registry entry `media_types_filter`.
It accepts at most 512 characters of distinct canonical CSV IDs, in configured
order, ORs those IDs with bound SQL parameters, then ANDs every other filter.
Malformed, duplicate, unknown, empty or simultaneous single/multiple selections
are refused by initial/HTMX/v1 readers. Only HTML readers normalize native
multiple-select repeated keys; v1's existing repeated-key refusal runs first.
The alternative controls clear each other before HTMX serialization. Both type
filters are excluded together from type counts; other counts retain the union
and count distinct items. An effective single type drives creator/status labels
separately from the legacy control's state. OOB swaps, chips, history, restore,
pagination and a native no-JS form use the same registry values. No schema,
taxonomy, account-persistence or API authentication change is involved.

**Browse's list-view columns are declared the same way, in
`app/browse_columns.py`.** It is the filter registry's sibling and exists for
the same reason: the `<thead>` in `fragments/item_grid.html`, the `<td>` cells
in `fragments/item_row.html` and two hard-coded sentinel `colspan`s each spelled
the column set out independently, so a column added to one and not the others
broke silently. Now one `BrowseColumn` tuple drives all four — `column_count()`
is the sentinel colspan, and `client_config()` ships the set to `browse.js`
through a `type="application/json"` block, the same CSP-safe hand-off the filters
use.

Three columns are `locked` (the select checkbox, the cover, and Title, which is
the row's only link to the item) and are always rendered. The rest are toggled
**client-side only**: the server renders every `<td>` on every row regardless,
and the picker flips `x-show="visibleCols.<name>"`. That keeps column choice out
of the querystring — it is a per-browser display preference in `localStorage`,
not part of a shareable Browse URL — at the cost of a few hidden cells per row.
The bindings are a single-level member access on purpose; a `cols.includes(...)`
call is the shape the Alpine CSP build cannot parse.

Since 0.18.0 these columns carry **no responsive breakpoint classes**. Tailwind's
`hidden md:table-cell` is a class rule and `x-show` toggles an inline style, so
the two cannot coexist — a column the reader switched on would stay hidden at
narrow widths with no explanation. The user's selection is therefore
authoritative at every width, and a wide selection scrolls horizontally inside
the table's own `overflow-x-auto` container rather than the page. That
distinction is what keeps the responsive gate in `tests/e2e/test_responsive.py`
meaningful: it compares document `scrollWidth` against `clientWidth`, which an
inner scroll container does not affect.

Store Mode is a PWA: a service worker precaches the
store page and the library ISBN set lives in the browser; unknown scans
queue locally and flush via `/api/store/queue`. **Both are per library.** The
page carries the identity it was rendered for (`data-household-id`,
`data-user-id`); the dataset lives under `shelf-store-data:<household>:<user>`,
and every other `shelf-store-data*` key is removed on load, so a switch of
library or user never reads another's titles. A queue entry is
`{isbn, at, household_id}`, deduplicated on `(household_id, isbn)`; an entry
queued before libraries existed is stamped with the current library on first
load. The flush sends one library's entries per batch, the current library's
first, with that `household_id` in the body. The route answers a batch whose
`household_id` is not the active library with `409 {"error":
"library_mismatch"}` before any read or write; the page keeps those entries,
skips that library for the rest of the flush, and says why, so a mixed queue
never blocks or mis-files. A body with no `household_id` (an old cached
`store.js`) is taken as the active library. The flush route's invariant is
that **a queued scan is never lost**: the client removes a flushed code from
its queue on the response, so a bare refusal would destroy the scan. A code
that fails the value stage is therefore saved the same way a failed metadata
lookup is — a bare wishlist row with `isbn` NULL and the raw code (bounded to
32 characters) in the title, under "Unreadable barcode", or "Not a book
barcode (ISBN)" when the code is a valid non-ISBN EAN/UPC (both in the
library's language) — and returned as `unreadable` for the page to
count. The other half of the contract is what the client may do with an
answer. Every result, on every branch, echoes the string the client sent as
`code` and carries the row's real `owned` as a boolean; the page indexes each
result under `code` and the ISBN-13 and drops it from the queue by `code`,
with no per-status branch, so a status added later cannot be silently
mis-indexed and an ISBN-10 is matched by what was sent. One flush is in flight
at a time: a scan made meanwhile joins the queue, and the flush drains it in
sequential batches of 50, stopping on an empty queue, a failed request, or a
round that removed nothing. A save that loses the insert race to another
flush answers as the existing row, through the same locked read the
existing-row guard uses, rather than failing. Precaching is cache-first, so
the cache name has to change whenever a precached file does — `SW_VERSION` is
generated from a digest of the precache contents by `make css` rather than
typed by hand (see `docs/development.md` § Service worker versioning).

### Item routers

The item routes are four modules sharing the `/api` prefix: `items.py` (scan,
CRUD, search, bulk operations), `items_covers.py` (status polling, retry,
manual search and selection, upload, removal, bulk sweeps), `items_csv.py`
(export and import; the import's row mapping, write pre-checks and per-request
location cache live in `services/csv_import.py`) and `items_catalog.py` (search-a-provider-then-add for
video games, books and DVDs). Helpers more than one of them needs — metadata
lookup, the save path, cover resolution, the scan log, UPC scanning — live in
`items_common.py`, which other packages also import (`pages.py` for
`SORT_OPTIONS`, `services/cover_queue.py` for `resolve_missing_cover`,
`store.py` and `intake.py` for the save path). Callers import that module and
call through it rather than from-importing its names.

Two further modules sit beside them and are **not** routers — they hold
functions the routers call, split out under `items.py`'s 1600-line cap rather
than to add a surface. `items_scan_modes.py` carries what a scan *does* to an
item that already exists (lend, return, move, lookup, quick-rate; Inventory
has its own module, `scan_inventory.py`, since 0.70.0) as plain handlers taking everything but the database and the scan log as arguments;
`services/item_merge.py` is the same shape for merge. Split on 2026-09-07, when
two independent changes together pushed the module past the cap.

`reparent_children` moves every child record of the merged-away row onto the
kept one before the `DELETE`, because each child table is `ON DELETE CASCADE`.
List membership moves through `lists.reparent`, which lives in the module that
owns `list_items` rather than beside the other reparent helpers, and carries
one rule the others do not: an **owned** keeper sheds the wishlist membership
it just inherited, since owning a thing and wanting it cannot both be true.
`romm_records`, `komga_records`, `periodical_issues` and the `music_*` tables
are deliberately left to the cascade — each keys a single item by design.

Each media family that needed its own page got its own router rather than more
of `items.py`: `music.py`, `periodicals.py`, `shelf_fill.py`,
`location_order.py`, and `romm.py` / `komga.py` for the two sync integrations.
All are registered in `app/main.py` — **registration happens there and nowhere
else**, never at package import time.

Board games (`items_board_games.py`, #167) follow the same rule. A board
game's barcode says nothing about the game, so the scan goes to **GameUPC**
(`services/gameupc.py`: EAN/UPC → BoardGameGeek ids with a confidence each)
and then to **BGG's XML API2** (`services/bgg.py`, Bearer token) for the
details: players, play time (stored in `duration_mins`), minimum age,
designers, publisher and box art. A verified or clearly leading GameUPC
candidate is filed at once; otherwise the card lists the candidates and the
barcode rides along on the chosen one. Under Auto, `_scan_upc` asks GameUPC
first, but only with a GameUPC key of the library's own — never on GameUPC's
shared test key, which every keyless install would hit on every Auto scan,
and a library without one pays no extra request — and only a barcode GameUPC ties
to at least one BGG game goes this way; everything else carries on to UPC Item
DB as before. Both hosts are paced through `outbound.py`. The cover picker
asks BGG for the game's printings (`versions=1`) and offers each edition's box,
the viewer's language first; **Update from BGG** fills only empty fields and a
missing cover, never a value already on the item.

BGG's categories ("Puzzle", "Party Game", …) and a handful of mechanics a
player picks a game by ("Cooperative", "Trick-taking", …) are filed as
ordinary tags in the same transaction as the row (`services/bgg_tags.py`), so
the Browse tag filter answers "show me the puzzle games" with no new column.
Browse adds **Players** ("3 players" matches every game whose range holds 3)
and **Play time** (four buckets over `duration_mins`), both declared in
`browse_filters.py` and shown only when the library holds a board game.

Tag names are stored data every user shares, so they are written in the
**library's language** (`i18n.library_locale()`: `SHELF_DEFAULT_LANGUAGE`
while the translated UI is on, else English), never the language of whoever
scanned: they go through `i18n.library_pgettext`, marked with `NC_`, a
context-carrying `N_`, so the category "Book" is not the media type "Book".
The tags are filed once, with the row; **Update from BGG** leaves them alone,
so a tag the user removed stays removed.
The starter tag suggestions (`config.TAG_SUGGESTIONS`, marked `NC_("tag", …)`)
are offered in the library's language for the same reason.

A game is filed under the title most of the library language's BGG printings
carry ("Zug um Zug" for Ticket to Ride; `bgg.localize`), with that printing's
box art. BGG's own name is kept in `items.original_title` (migration 63),
which Browse search matches, the item page shows and the edit form can
change, so a search for "Ticket to Ride" still finds the game. **Update from
BGG** renames a title only while it is still BGG's English name, and fills
`original_title` only when it is empty.

### Writing items

Every path that creates an item — scan, manual add, CSV import, photo intake,
Hardcover sync and discover, Audiobookshelf, Komga and RomM sync, the store's
offline queue, music and periodical adds, the game/DVD/book adds, archive
import — goes through `insert_item()` in `app/services/item_write.py`. It reads the column set from
the live table rather than carrying its own copy, raises on an unknown field
instead of dropping it, and leaves unset columns to their `SCHEMA` defaults.
Callers pass their own connection so the insert and any follow-up writes share
one transaction. It is also where the physical-copy projection happens: a write
that carries `location_id` calls `item_copies.sync_primary_location()` on the
same connection, so every add and edit surface keeps an item's primary copy in
step without any of them knowing copies exist.

Field names were the first invariant; **values are the second.** The same
module holds the one value stage, `validate_item_fields()`, and every write
runs it: `insert_item()`, and the two update funnels that carry every
user-supplied edit — `update_item_fields()` for one row (the edit form, the
scan card's move / inventory / quick-rate modes, reading status, CSV's
reading-tracker update, the syncs) and `update_items_fields()` for bulk edit.
The rules, enforced once: an ISBN must pass its check digit, and setting
either ISBN column rewrites **both** from the canonical 13/10 pair
(`isbn.canonical_isbn_pair`, a 979 has no ISBN-10); `media_type` must be a
`MEDIA_TYPES` key; a `location_id` must exist; a `platform` must be a
configured game platform; `reading_status` is one of `want_to_read`,
`reading`, `read`; `owned` is 0 or 1. A field an update does not carry is not
validated, so touching `notes` never reads `isbn`. The four personal columns
pass the same validation and are then written to the scope user's
`user_item_state` row, not to `items` (see *Households → Personal state*).

**The edit route decides what to carry.** That last rule is the one lever a
caller has, and `update_item` uses it for the two identifier fields. The edit
form re-posts every control on every save, so a row whose stored `isbn` or
`upc` predates today's validation would bounce off the funnel on *any* edit —
a title fix included. The route therefore reads the row once at the top of its
`with get_db()` block and drops `isbn` or `upc` from the write when the
submitted value both equals the stored one **and** fails the same predicate
the funnel or the route would apply (`isbn.canonical_isbn_pair`,
`upc.canonical_retail_barcode`). A *changed* value is validated exactly as
before, and a valid unchanged ISBN still flows through, so the funnel keeps
repairing a stale `isbn10` from the canonical pair — which is why the rule is
"unchanged **and** refused" rather than the simpler "unchanged". The funnel
itself is untouched: relaxing it there would also stop `sync_primary_location`
re-mirroring an unchanged `location_id`. `item_edit` in `app/routers/pages.py`
computes the same two predicates so the form can mark a stored value it is
letting through. The UPC check moved inside the DB block for this, making the
route's order exemption → UPC check → conflict lookup → funnel.

**Tag logic lives in `app/services/tags.py`**, with `routers/tags.py` as a thin
HTTP wrapper over it. It holds name normalisation, get-or-create (an existing
tag wins outright — its scope is never overwritten), attach/detach with orphan
collection, a grouped `tags_for_items` for export paths, and the scoped
suggestion list, plus the bulk and manager operations (`bulk_tag`,
`update_tag`, `delete_tag`). Every function runs in the caller's transaction,
opens no connection of its own and logs nothing, because callers may hold a
write lock around it.

The routes: editors add and remove one item's tags
(`POST /api/items/{id}/tags`, `DELETE /api/items/{id}/tags/{tag_id}`, both
HTMX fragment swaps used by the item page and the edit page) and a Browse
selection's (`POST /api/items/bulk-tags`, JSON, all or nothing — any id not in
`items_live` refuses the whole request). All three take `BEGIN IMMEDIATE`
before their liveness check (G18). `bulk-tags` lives in `routers/tags.py`
despite its path because `items.py` is at its size cap, and `main.py` includes
`tags.router` **before** `items.router` for it: `items.py`'s
`POST /items/{item_id}` also matches `/items/bulk-tags` — the int annotation
validates after path selection, it does not select — and the first match
wins. Admins rename, re-scope and delete through two plain form routes,
`POST /api/tags/{id}/update` and `POST /api/tags/{id}/delete`, which 303 back to
`/settings` or `/settings?tag_error=<code>`; a rename collision is caught by
the household's `UNIQUE(household_id, name COLLATE NOCASE)` key rather than a pre-read. The admin gate is per route,
since the same router carries the editor routes.

**Add-time defaults ride the insert funnel's transaction.** Two
`ContextVar` blocks carry what the Scan card sets for a session:
`tags_svc.default_tags(raw)` and `item_write.default_reading_status(raw)`. An
add route wraps its insert in them, and `insert_item` applies them to the row
it inserts or restores, on the same connection, so the item and its defaults
commit together or not at all (G118). Only a row the funnel files takes them —
a `duplicate`, `promoted` or `in_trash` result never reaches the funnel. Each
block empties itself on exit, so a background task spawned inside it does not
inherit it.

- **Default tags** attach to a fresh row and to a restored one alike: tags are
  additive. `POST /api/scan` (a thin wrapper over `_scan_isbn_inner`, which is
  also what Shelf Fill's scan reaches), the three catalog adds,
  `POST /api/items/manual` and Photo Intake's confirm loop each open the block.
- **The default reading status** is validated when the block is *entered*, so
  an unknown value renders the route's error card before any lookup or
  insert. It is set on a fresh row only when the caller passed no status and
  the type carries one (`STATUS_MEDIA_TYPES`), and on a restored row only when
  that row's status is NULL — a status is one value, and restore never
  overwrites what the user left. It records no dates and no `reading_log` row.
  Only the Scan page's sites open it: the scan wrapper, the three catalog adds
  and manual add. Shelf Fill passes an empty value through the scan wrapper,
  and Photo Intake does not open it.

The scan's two legacy-barcode continuation forms echo `tags` and
`reading_status` as hidden inputs, so the item that finally lands still
carries both.

**Wishlist membership is a list, not a column.** All three funnels accept a
virtual `wishlisted: bool` field, popped before the name check so it never
reaches the statement and applied through `app/services/lists.py` — the only
module that writes `list_items`, enforced by a source guard the way
`item_copies.py` is for copies. One rule lives in the funnel: **writing
`owned = 1` removes membership**, which is what makes every promotion path
correct without knowing the list exists. The single contradiction the funnel
refuses is an *owned* item on the wishlist (`InvalidWishlisted`), and it is
refused **before anything is written** — an archive import catches per-item
exceptions and carries on, so a raise after the insert would leave a
half-written record behind (`GOTCHAS.md` G85). Ownership is judged
*effective*, not submitted: an absent `owned` on insert means the `SCHEMA`
default of 1, and a partial update means the row's current value.

> **Three states.** `owned` answers *do I have a copy?*; wishlist
> membership answers *do I want one?* The one coupling between them is
> `owned = 1` ⇒ not a member, so an item is exactly one of **owned**,
> **wishlisted** (`owned = 0`, a member) or **neither** (`owned = 0`, not a
> member). `lists.WISHLISTED_SQL` and `lists.NEITHER_SQL` are the SQL for
> the two unowned states, and `tests/conftest.py`'s
> `_assert_ownership_partition` is called after every writer to prove the
> coupling. Readers follow from the states: the valuation (total, report,
> snapshot, sweeps, the Stats tile) counts `owned = 1` only; the Store Mode
> manifest carries owned and wishlisted rows only, so a neither row reads
> *Not in library* offline and a flush adds it to the wishlist; Add mode's
> duplicate guards promote a wishlisted row to owned (`item_write.
> promote_wishlisted`, status `promoted`) under the same `BEGIN IMMEDIATE`
> as the guard read.

**When a route decides on a `SELECT`, the transaction is the third.** Every
add path that reads a duplicate guard and then inserts on the answer runs both
inside one `BEGIN IMMEDIATE` transaction, taken as the first statement of the
block — photo intake's confirm, the UPC scan flow, the game, DVD and Hardcover
adds, the borrower delete. `get_db()` hands back sqlite3's deferred isolation,
which opens no transaction for a bare `SELECT`, so a route that guards in one
block and inserts in another takes its write lock only at the INSERT, and
anything a rival committed in the window is acted on blind: two overlapping
photo confirmations, or a double-clicked *Add*, both pass the guard and both
insert. The ISBN and UPC paths are additionally fail-safe by constraint —
`UNIQUE(household_id, isbn, media_type)` and the matching UPC index — and classify the
`IntegrityError` back into the duplicate answer; the title-keyed paths have no
constraint behind them, so the transaction is the whole of their defence
(`GOTCHAS.md` G18).

Two rules follow from it. **A pre-check that runs before an outbound lookup
decides nothing** — photo intake and the UPC scan both query before their
provider calls, purely to skip a paced request on a plainly-owned row, and the
locked re-check below is what decides; holding the write lock across that
network I/O would stall every other writer for up to `HTTP_TIMEOUT`. And
**nothing that opens a second connection runs inside the block**: the scan-log
write and the template render happen after it closes, because a second
connection blocks on the lock the block still holds until SQLite's busy timeout
(`GOTCHAS.md` G3). The block carries its outcome out — `existing`, `item_id`,
`value_error` — and the caller acts on it afterwards.

A failed rule raises a typed subclass of `ItemValueError` (a `ValueError`,
defined in `services/write_targets.py` so the pre-existing
`UnknownLocationError` can sit under it): `InvalidIsbn`, `UnknownMediaType`,
`UnknownLocationError`, `UnknownPlatform`, `InvalidReadingStatus`,
`InvalidOwned`, `IdentifierInTrash`. Each carries a stable `code` and the `field` it belongs to;
the message is the sentence a user reads. Routes reduce to one
`except ItemValueError` and render it on their own surface — the scan card's
error arm, the edit form's `?error=<code>` banner (copy lives in the
template, keyed on the code), a `{"ok": false, "message": …}` body, a
per-row `errors` line on CSV import. Two provider-backed boundaries also
check the ISBN digit and the location *before* their lookup (`/api/scan`'s
add mode, `/api/books/add`), so a mistyped value never costs a network call;
lookup modes keep the permissive `to_isbn13`, so an old row whose stored
ISBN fails the check is still found by a scan.

**A user's value is refused; a provider's is dropped.** The funnel is strict
in both cases. A value typed into a form, a CSV row, or the store queue is
refused with its message. An ISBN that arrives from a provider — an
Audiobookshelf record, a Hardcover edition, an Open Library title-search hit,
a row in a portable archive — is pre-cleaned at the call site with
`canonical_isbn_pair()` and stored as `NULL` when it fails, with a warning in
the log (and, for an archive, a line in the import's error report), because a
sync or a restore that refuses a whole row over a bad ISBN loses data. The
visible consequence: Audiobookshelf ASINs are no longer stored in `isbn`, and
a row that carried one from an earlier sync is cleared on the next.

**The two funnels own the collision-with-Trash rule.** A trashed row keeps its
household's `UNIQUE(household_id, isbn, media_type)` and UPC slots — the
constraints see it — so a write that claims one of those slots is not an
ordinary duplicate. It is resolved in one place per direction, rather than at
each of the ~20 duplicate guards, which stay on `items_live` and correctly miss
a trashed row:

- **`insert_item` restores or refuses.** Before its `INSERT`, a write carrying
  an `isbn` or a `upc` looks for a trashed row holding the slot it is about to
  claim. By default — a **person** re-adding something — it restores that row
  and returns its id, leaving every stored field alone and applying the
  caller's ownership intent only toward owned. With `restore_trashed=False` —
  a **machine** re-syncing — it raises `IdentifierInTrash` and writes nothing,
  so a background sync never resurrects what a person deleted. The return is
  an `ItemId`, an `int` subclass carrying `.restored`, read through
  `was_restored()` *before* the id is transformed (arithmetic returns a plain
  `int`). A write with neither identifier looks nothing up and cannot restore.
- **The update funnel refuses.** `_execute_update` calls
  `refuse_trash_collision()` before its statement: an edit that would move a
  live row onto a trashed row's slot raises `IdentifierInTrash`, naming the
  trashed title and both ways out. It cannot restore — the user is editing a
  *different* item. It fires on a `media_type`-only change too, since the slot
  is `(isbn, media_type)`, and checks every target of a bulk update before
  writing, so a mixed selection refuses whole.

The `sqlite3.IntegrityError` handlers at the add routes therefore mean what
their comments say again — a lost race, not a trashed twin.

Four places cannot reach the funnel's rule and carry it themselves. Music's
and periodicals' earliest duplicate guards read a child table with no items
join, so they restore at that guard, before a redirect to a page that would
bounce to Browse. CSV import's dedup reads find an existing row directly — no
`INSERT` to fold into — and restore it there. The portable archive import
classifies every record before it writes anything (`_classify` in
`services/archive.py`, shared by the plan and apply stages): a live record
whose twin is in Trash gets a **`restore`** verdict, found by its own physical
lookup over ISBN, UPC *and* title/author — the funnel keys on ISBN and UPC
only, so an ISBN-less record would otherwise land as a second live row beside
its trashed twin. And the external-id matchers of
the four syncs (Audiobookshelf's `abs_id`, Komga's and RomM's record tables,
Hardcover's `hardcover_book_id`) read the physical relation so a trashed twin
is *seen* and skipped, counted as `in_trash`: through the view, an ISBN-less
item would miss and be duplicated, and a Komga or RomM record would be hidden,
tripping its table's primary key on the re-insert and rolling the whole sync
block back.

**Live wins wherever the key is not unique.** The funnel's own lookups need no
ordering — a trashed row holding a unique slot means there is no live holder.
But CSV's title/author fallback, the Audible import's ASIN and widened
title rungs (`csv_import.match_audiobook`), `find_duplicate_issue`, `abs_id`
and `hardcover_book_id` are covered by no unique index, so each lets a live row win
and acts on a trashed hit only when no live row matches. Without that, deleting
one of two equal matches and re-importing resurrects the deleted one.

**`deleted_at` is written by exactly four functions** — `item_write.trash_item`
/ `restore_item` and `item_copies.trash_copy` / `restore_copy` — and both
funnels refuse it as a caller-supplied field name, so it cannot be reached
through `update_item_fields` either. A source pin in `tests/test_item_write.py`
holds the four-function claim by enclosing function, not by file. Four routes
put rows into Trash — the item delete (`routers/items.delete_item`, also what
Browse's bulk delete loops over), Remove copy (`routers/item_copies`), the
Audiobookshelf excluded- and remapped-library cleanup (`routers/sync`, which
visits every household) and CSV import, for a
row its file marks `deleted` (`routers/items_csv`) — and
`tests/test_trash_funnel.py` pins exactly those four. The archive import is the
fifth caller, from `services/archive.py`: a record in its source's Trash is
created and then trashed with the source's own date, which is what
`trash_item`'s and `trash_copy`'s optional `at` exists for (validated first: a
malformed or future date means "now"). Carrying `deleted_at` is also why the
archive's `FORMAT_VERSION` is 2 — an older reader refuses the archive rather
than importing its Trash as live rows; a version 1 archive imports every row
live. **No import ever
trashes a row that was live before it ran** — a record that matches a live
item is skipped or updated whatever its file says. None of them touches
`scan_log`: the link survives, recent scans join `items_live`, and a restore
re-links it for free.

**`DELETE FROM items` lives in exactly three functions** — `merge_items`
(`routers/items.py`, the husk, after `item_merge.reparent_children` has moved
every child including trashed copies), `_retire_kids_book` (`database.py`, a
twin folded into its book), and `trash.purge_item` (Trash's Delete permanently,
which accepts only a trashed row and nulls `scan_log.item_id` first, the one
child without an `ON DELETE` clause). A purge is the one place the child
cascades should fire. A source pin in `tests/test_item_write.py` holds the
claim by `(path, enclosing function)` over the same comment-stripped buffer as
the other pins, so prose in a docstring counts and a comment does not. Cover
files are never unlinked, on any delete path.

**The Trash service** (`app/services/trash.py`) owns retention and nothing
deletes on a timer. `trash_retention_days` (default 180; `0` means nothing
expires) is read with `get_setting`. **"Expired" is one predicate**,
`expired_clause(days, alias)`, shared by the count, the Trash page's filter and
Empty expired; a copy expires on its own clock only while its item is live — a
trashed item's copies are counted, listed and purged with the item.
`expired_count()` is a module-level cache with a one-hour TTL rather than a
background sweep, invalidated from three classes of writer: the four funnel
functions, the purges, and the retention setting's save. With a connection it
reads fresh and leaves the cache alone, for callers inside a transaction. The
banner's dismissal is a `settings` row (`trash_nag_dismissed_count`) riding in
the same cache entry, written under `BEGIN IMMEDIATE` with the count it
records; the banner returns when the count exceeds it.

The rule is pinned structurally. `tests/test_item_write.py` requires that
`INSERT INTO items` exists only in `item_write.py`, and that every raw
`UPDATE items SET` outside it matches an allowlist of system-managed writes
(`cover_path`, `estimated_value`, the Hardcover ids, the `location_id = NULL`
and `platform = NULL` cascades, the name-keyed series rename, three
migrations) — a new user-value write anywhere else fails the suite, and so
does a stale allowlist entry.

### Reading items and copies

`GET /item/{item_id}/copies/{copy_id}/locate` is viewer-readable exact-copy
context. `copy_locator.context` reads the live pair, real parent IDs (at most
32 nodes) and at most three direct copies on either side in one explicit
read transaction. It never substitutes the primary copy/item location or uses
a caller-supplied location hint. Missing/trashed/mismatched pairs get the same
404; missing/cyclic/deep hierarchy and null/tied/missing positions stay explicit.
The SQL window matches Arrange's display order and bounds returned rows, not
database work. Nothing writes, repairs order, clears a mark or calls a provider;
recorded location/order is not proof of physical presence. Links are ordinary
native navigation and work without JavaScript.

The mirror of the write funnel: **every read of `items` in `app/` goes through
the `items_live` view, and every read of `item_copies` goes through
`copies_live`** — never the physical table. Both views are also scoped to the
connection's household, and the same lint now covers every tenant table (see
*Households*). `make check-deleted`
(`scripts/check_items_live.py`, in `checks-fast`) enforces both, and
`tests/test_items_live_lint.py` runs the same checks inside `make test`, so a
new direct read fails the suite as well as the lint.

**It is one script with two blocks, not two scripts.** Each relation has its own
pattern and its own allowlist, but they share one normaliser and one
span-matcher. Two scripts would mean two allowlist formats and two suppression
rules for one invariant — and the window bug described below was fixed in one
place and would have had to be remembered in the other.

Two details decide whether the guard actually guards:

- **It matches `JOIN` as well as `FROM`, for both relations.** Four files reach
  `items` only through a join and contain no `FROM items` at all
  (`routers/checkouts.py`, `routers/periodicals.py`, `services/location_order.py`,
  `services/romm_records.py`), so a guard keyed on `FROM` alone would pass them
  while they read deleted rows forever. The same holds on the copies side —
  the audit's expected-set `LEFT JOIN` in `services/audits.py` is a copies read whose
  only relation keyword is `JOIN`. A `DELETE FROM` on either table matches the
  pattern and is excluded, because it is a write.
- **It strips a string literal's prefix together with its opening quote.**
  Otherwise `f"FROM items i "` normalises to `fFROM items` and slips past the
  word boundary; three statements had exactly that shape at census.

Some reads stay on the physical tables, each allowlisted by repository-relative
path — never by basename — with its reason at the entry. On the **items** side
(the current entries and counts are in `scripts/check_items_live.py`'s
`ALLOWLIST`; the classes are):

- the `items_live` CREATE in `get_db()` itself — the seam reads the physical
  table by definition, and so does the `copies_live` CREATE, which joins `items`;
- the four historical backfills inside the append-only `MIGRATIONS` tuple, which
  ran against the table at a past schema version;
- `_find_item_by_barcode`'s two lookups (`routers/items_scan_modes.py`) and the CSV dedup
  reads (`routers/items_csv.py` — ISBN, UPC for an ISBN-less row, then
  title/author) — the existing-item scan and import paths must
  still *see* a soft-deleted row, so that a restore can match on it rather
  than creating a duplicate. CSV import now restores through it, ordering live
  rows first;
- the `series_meta` garbage collector in `database.py` — a soft-deleted item
  keeps its series alive, so restoring it finds the series intact;
- `_barcode_conflict`'s join (`routers/item_copies.py`) — see the class below;
- `_retire_kids_book`'s two reads in `database.py` — its short-circuit and its
  re-read under the write lock, because a trashed `kids_book` row must be
  rewritten too, and its twin lookup, which predicts the household's
  `UNIQUE(household_id, isbn, media_type)` collision the rewrite would otherwise hand to the
  database;
- the collision-with-Trash lookups in `services/item_write.py` — the insert
  funnel's two slot lookups, the update funnel's two, and `trashed_title`,
  which names the blocking row on the edit page. They read the physical table
  because the constraints do;
- the four sync external-id matchers — `services/audiobookshelf.py`,
  `services/komga_records.py`, `services/romm_records.py`,
  `routers/hardcover.py` — which must *see* a trashed twin in order to leave
  it alone (see *Writing items* above);
- the Trash service (`services/trash.py`) — the expired count and the ids Empty
  expired purges, `copy_state` (which tells `restore_copy`'s three `None`
  outcomes apart), `purge_item`'s guard and the Trash page's listing. Trash is
  the one surface whose whole job is the rows the views hide;
- the two portable exports, which carry Trash: the archive's item read
  (`services/archive.py`) and the CSV export's editor/admin branch
  (`routers/items_csv.py` — a viewer's export stays on `items_live`, because
  the Trash page is editor-only);
- the archive import's trashed-twin lookup (`services/archive.py`, three
  statements: ISBN, UPC, title/author) and its pre-import `MAX(id)` bound, one
  statement text read by both the plan and apply stages. The bound is physical
  so a trashed row numbered above the live maximum is still inside it.

On the **copies** side (`COPIES_ALLOWLIST` in the same script) **most entries are one class: a
read that exists to predict a UNIQUE violation reads the physical table,
because the constraint does.** A trashed row still occupies its unique slot, so
a guard asking "will this insert collide?" must see trashed rows or it predicts
*no collision* and hands the collision to SQLite. `item_copies` carries three
such rules, and each has its mirroring reads:

| rule | reads that stay physical |
|---|---|
| `UNIQUE(item_id, copy_number)` | `sync_primary_location` and `add_copy`'s `MAX` half (`services/item_copies.py`); `_reparent_copies` (`services/item_merge.py`) |
| `copy_barcode UNIQUE` | `_barcode_conflict` (`routers/item_copies.py`); the archive import's clash read (`services/archive.py`) |
| the literal `copy_number = 1` in the backfill | `backfill_legacy_locations` (`services/item_copies.py`), plus migration 26, its append-only twin |

Two consequences are easy to get wrong. **A join is part of the read**:
`_barcode_conflict` is `FROM item_copies c JOIN items i`, both physical, because
an inner join to `items_live` would hide a trashed *item's* copy just as
effectively as reading the view would. And **one statement can carry both
classes** — `add_copy` reads the highest `copy_number` (predicts the constraint)
and whether the item has any copy at all (an ordinary read) and is therefore
split in two, the `MAX` on `item_copies` and the `COUNT(*)` on `copies_live`.

**The other eight are a different class, and say so at their entries**, because
a reader who generalises the rule above would "fix" them by repointing them at
the view. All read the physical table to find a row the view deliberately
hides, and none predicts a constraint: `restore_copy` and `purge_copy`
(`services/item_copies.py`), which have to start from the trashed copy they act
on; the four Trash service reads above that join copies; the archive export's
`_copies_by_item` (`services/archive.py`), which carries trashed copies into the
archive; and `_reparent_copies`' row-selection read
(`services/item_merge.py`), which moves a merged item's trashed copies onto the
keeper — through the view they would stay parented to the husk and be destroyed
by its `ON DELETE CASCADE`, losing a restorable row for good.

The partial unique index `idx_item_copies_one_primary` needs no exemption,
because `trash_copy` demotes a copy in the same statement that stamps it
(`tests/test_trash_funnel.py::TestTheGeminiN1Contract` pins it). That is what
lets `add_copy` decide primary from a `copies_live` census unchanged: without
the demote, trashing an item's only primary copy and adding another would
collide with the trashed row still holding the slot. The three primary-lookup
reads that go through the view depend on the same contract.

A stale allowlist entry fails the suite, exactly as the write funnel's does, and
so does one whose declared hit count drifts from what the code produces.

## Testing

Two suites, and they **cannot share one pytest invocation**: the unit and
integration tests run in-process against a temp data directory, while the E2E
tests drive a real browser against a uvicorn subprocess that the fixtures boot
themselves. `make test` runs the first, `make test-e2e` the second.

**The release gate makes no live third-party call.** That is a stated
invariant, not an accident of which tests happen to be written. For UPC Item DB
it is enforced structurally: `tests/e2e/conftest.py::upc_stub` is a session-scoped
stdlib HTTP server that replays responses recorded under `tests/fixtures/`, and
`_boot_server` injects its URL into the *fixed* environment block every E2E
server gets — so no test opts in, and an inherited `SHELF_UPC_LOOKUP_URL` from
the developer's shell cannot displace it. The stub host is deliberately absent
from `HOST_RATE_LIMITS`. The same stub fronts the ISSN portal: `_boot_server`
  also points `SHELF_ISSN_PORTAL_URL` (`config.issn_portal_url()`, read at call
time) at it. `SHELF_CROSSREF_JOURNAL_URL` is also in that fixed block: the
Portal miss asks the same local stub for Crossref, not the live provider.
Both serial paths answer404, so a977 scan in E2E degrades to the manual-title
card rather than reaching either provider. Dedicated tests use synthetic local
journal envelopes for success and verify dispatch under a URL prefix too.
TMDb and IGDB need no equivalent: they are
credential-gated and skip cleanly when no key is configured.

**The `live` marker and `tests/contract/`.** A test that really does call a
third party is marked `live` and lives in `tests/contract/`, which every
gate-running and test-counting command excludes. `make test-contract` is the
only target that runs them, and it is run at release — never on a gate, and
never in `test-all`, `verify` or the pre-push hook. Today there is one: it
proves the recorded UPC Item DB fixture still matches what the live endpoint
serves. It spends one lookup from a 100-per-day trial budget, so when that
budget is already spent it **skips**, with the quota reset time in the skip
reason, rather than failing a release for a reason unrelated to the change.
A skip means the contract went unchecked — read the reason, record it, and do
not wait for it.

## Security posture

Non-root container, HTTPS from first boot by default (`SHELF_TLS=off` hands TLS to a proxy), strict CSP, CSRF everywhere
(a fetch-metadata gate plus a double-submit token), a request-body cap at the edge,
bcrypt with a constant-cost login path (an unknown username costs the same
as a wrong password, so timing does not enumerate accounts), short-lived
sliding JWTs, per-IP rate limiting (per-token on `/api/v1`, per-network on sign-in), encrypted secrets,
write-only credential fields, allow-listed image hosts for cover downloads,
`noindex` + unguessable tokens on share links and invite links, and per-library
roles checked against the membership on every request.

**A member's notification URL is a server-side POST to an address they
choose.** The personal URL on the Account page (`POST /api/account/notify`,
`/api/account/notify-test`) lets any owner or member of some library aim
Shelf's outbound POSTs, so it is limited to them (`auth.may_set_notify_url`,
403 for a viewer-only account), stored encrypted in `user_settings`, never
rendered back, and logged by scheme and host only. It is checked by the same
rule as the server-wide URL and the Audiobookshelf URL
(`app/services/integration_url.py`): `http` or `https` and a hostname, with
**no address-range check** — LAN and localhost targets are the normal case
for a self-hosted ntfy. A test send answers only a fixed `{ok, message}`;
nothing from the target's response reaches the caller. The personal
Hardcover token on the same page follows the same write-only rule and is
never returned or logged.

**Covers are private to signed-in users, and to their household.** `/covers/`
needs a session, so the sequential `<item id>.jpg` names enumerate nothing for
an anonymous caller, and neither does a `preview_<isbn13>.jpg` left by an
unsaved scan. `/covers/{name}` is a route, not a static mount
(`app/routers/cover_files.py`): `<id>.jpg` is served only when the item is the
requester's household's and its stored `cover_path` names that file, after a
real-path check that the file sits inside the covers directory. The lookup
reads the physical items table with the household predicate rather than
`items_live`, because the Trash page shows trashed items' covers. The route
serves through the static handler's `file_response`, so it keeps the ETag
and answers `If-None-Match` with 304; a plain file response would re-send every
cover on every Browse page. A preview is served to any session, whatever its
library: it is not yet any library's item. A share
visitor reaches only the link's own scope, through
`/share/{token}/cover/{id}`: the route looks the item up in `items_live` under
the link's scope, serves the file the row names (never a path built from the
URL), and answers every miss — out of scope, in Trash, no cover, unknown or
revoked token, Sharing off — with the unknown-token bytes. It is exempt from
the share limiter because a page holds up to 500 covers; the 128-bit token is
the defence. A capability-name scheme (unguessable file names, no session)
was rejected: it needs a schema change and an on-disk rename migration, and it
leaves a leaked URL working until its token rotates. An API token reads covers
through `/api/v1/items/{id}/cover`, which looks the item up in `items_live`
and serves only what `covers.cover_file` validates; the bearer is never read on
`/covers/` itself.

**The URL sub-path is configuration, never request data.** `SHELF_BASE_PATH`
is read once at startup and refused unless it is built from `A–Z a–z 0–9 . _
~ - /` with no empty, `.` or `..` segment, because it is written into HTML
attributes, Alpine expressions, script strings and response headers, and that
alphabet cannot break out of any of them. A prefix taken from a header such as
`X-Forwarded-Prefix` would hand that lever to anyone who can reach the
container. The session and CSRF cookies are scoped to the prefix, and logout
also clears a pair left at `/` from before the setting was turned on.

**Plain HTTP without a proxy keeps one CSRF gap.** Browsers send fetch
metadata only to HTTPS (and `localhost`) origins, so on a plain-HTTP install
the gate falls back to the `Origin` check, which covers form posts but not a
GET. A page on another port or subdomain of the same host can then still start
one of the `/api/` GET event streams with the user's cookie. Every HTTPS
install, direct or behind a proxy, is covered.

**What an anonymous login can write is bounded.** The submitted username is
logged as `repr(username[:64])`, marked when truncated, so neither its length
nor a control character reaches `log_entries`, and the table keeps at most its
newest 50,000 rows (pruned hourly or every 1,000 records).

**bcrypt never runs on the event loop.** Every hash and verify in a route goes
through the thread pool, and never while a write transaction is open, so a
burst of logins cannot stall other requests or hold SQLite's write lock.
**A restore outranks every earlier session:** it sets each user's token version
above the highest version this install issued before the restore, so no cookie
from before it authenticates afterwards. A restore does **not** revoke API
tokens: they are rows, not cookies, so a database backup brings its tokens
back with it.

**The database holds no key material.** The credential-encryption key
(`data/encryption.key`, or `SHELF_ENCRYPTION_KEY`) and the session-signing key
(`data/signing.key`, or `SECRET_KEY`) are both files in the data directory or
environment variables, so a database backup is ciphertext plus bcrypt password
hashes and nothing that opens either. The signing key lived in the `settings`
table until 0.30; the accessor relocates it to the key file on the first start
after upgrading, preserving the *value* — sessions survive, and
`migrate_sensitive_settings`, which opens pre-July legacy ciphertext with that
key, keeps working. A data directory that cannot be written keeps the old row
and warns, because a security improvement must not become an availability
outage. A stored credential that no longer opens under the current key logs one
warning naming the setting and reads as unset, rather than reaching a provider
as ciphertext.

**Outbound request URLs are not logged.** `httpx` logs the whole URL of every
request at INFO, and a filter over that line can blank a credential-named query
value but cannot save a secret carried in the **path** — which is exactly where
ntfy and Discord webhooks carry theirs. So the `httpx` logger is raised to
WARNING in `main.py`, which drops the line entirely; `httpx` has two log call
sites and both are `logger.info`, so nothing else is lost with it. Shelf's own
lines are what remain, and they are written to be safe: a failed notification
names the target's scheme and host only, and logs the exception's *type* rather
than the exception, whose string form carries the request URL.

`RedactQueryFilter` stays installed on the `httpx` logger as defence in depth
rather than as the primary control — it strips a URL's userinfo unconditionally
and blanks credential-named query values, so anything that logger does emit is
already clean. Where a provider accepts a credential in a header, Shelf uses one
and stays out of the question entirely: the optional Google Books key travels
only in `X-Goog-Api-Key`, and TMDb v3, which requires its key in the query
string, is the reason the query half of that filter exists at all.
See [SECURITY.md](../SECURITY.md).

**The container reports its own health.** The image's `HEALTHCHECK` runs
`app/healthcheck.py`, which sends `GET /health` to `127.0.0.1` inside the
container and exits 0 on a 2xx. The probe uses the standard library only and
never imports `app`. It reads `SHELF_TLS` and `SHELF_PORT` at run time **with
the same defaults as `entrypoint.sh`**: unset or empty `SHELF_TLS` means HTTPS,
and the port falls back to `18888`. A probe that disagreed with the entrypoint
would report a working container as unhealthy forever, so
`tests/test_entrypoint.py` runs both over the same environment and fails if
they differ. Certificate verification is off for this one call. The target is
loopback and the certificate is the container's own self-signed one, which
names no IP address. `HealthProbeAccessFilter` on the `uvicorn.access` logger
drops the access line for a 2xx `/health` response, so a probe every interval
does not bury the container log. A 503 still logs.

**A token in a URL path stays out of the log.** An invite link
(`/join/<token>`) and a share link (`/share/<token>`) carry their credential in
the path, which uvicorn's access line prints. `TokenPathAccessFilter`, on the
same `uvicorn.access` logger as the `/health` filter, replaces the token
segment with `…` in every string argument of the record and in its message,
not only the path slot, so a changed record shape cannot let a token through.
What follows the token (`/cover/12`, a query string) and a base-path prefix
are kept, and `/api/share/<id>/delete` is left alone. It edits records, never
drops them, and never raises. Access records never reach `log_entries` (the
`SQLiteHandler` is on the `app` logger, and `uvicorn.access` does not
propagate to it), and no route logs an invite token or its hash.
