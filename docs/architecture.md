# Architecture

A single FastAPI process, a SQLite file, server-rendered HTML with HTMX
swaps and small Alpine.js components. No queue, no cache server, no
separate frontend build beyond Tailwind.

## Request path

Middleware, outermost first (`app/main.py`). One stage wraps all the others,
always:

**PeerCapture → ProxyHeaders** (`app/proxy_trust.py`, pure ASGI). It records
the socket peer in `scope["shelf.socket_peer"]`, and whether that peer is in
the `SHELF_TRUST_PROXY` list in `scope["shelf.peer_trusted"]`. Only then does
it run uvicorn's own `ProxyHeadersMiddleware` class with that list, which
rewrites `scope["client"]` and `scope["scheme"]` from `X-Forwarded-For` and
`X-Forwarded-Proto` for a trusted peer. The walk is right to left and skips
every trusted hop; with `*`, uvicorn takes the **left-most** entry. Unset
trusts `127.0.0.1`, uvicorn's own default. The rewrite used to happen in the
server, with `entrypoint.sh` handing the list to uvicorn as
`FORWARDED_ALLOW_IPS`. It moved into the app because a server-level rewrite
leaves no trace of the hop that opened the socket, so nothing inside the app
could ask whether a request came from the proxy, and
[proxy sign-in](#proxy-sign-in) needs that answer. The container now runs
uvicorn with `--no-proxy-headers`. A hand-run uvicorn without the flag
rewrites twice; the second pass changes nothing, because the client it sees is
no longer a trusted peer. **Invariant: code that needs the hop that opened the
socket reads `scope["shelf.socket_peer"]`, or the verdict in
`scope["shelf.peer_trusted"]`, and never `request.client`**, which is the
rewritten client. Both keys are assigned on every `http` and `websocket`
scope, never `setdefault`, so a value an outer wrapper put there counts for
nothing.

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
   never touches a response, so event streams pass unbuffered. **A declared
   length over the ceiling is charged to no bucket:** BodyLimit sits outside
   RateLimit and answers before any inner stage runs. **A chunked body may
   already be charged:** the inner stages run first, and the body is counted
   only when the route reads it, so RateLimit has charged the request by the
   time the `413` goes out. An htmx request's `413` has an empty body and an
   `HX-Trigger` `shelfRefused` event of kind `body`. The event carries
   `limit_bytes`: an upload row's ceiling minus the multipart overhead, which
   is the route's own cap and the figure the docs give, else the ceiling
   itself (`body_limit.limit_for`). `static/js/app.js` turns it into a toast
   in the page's own catalog language, "That is larger than the N MB limit".
   Any other caller gets the plain-text `Request body too large`.
2. **SecurityHeaders** — strict CSP (scripts only from Shelf itself: no
   inline scripts, no `eval`, no CDNs; inline styles are allowed), frame/denial
   headers, and HSTS only when `request.url.scheme` is `https`.
3. **RateLimit** — per-IP sliding window on `/api/`, `/share/`, `/join/`,
   `/login`, `/setup`. **A share page's covers are not charged:** `/share/{token}/cover/{id}`
   passes straight through, because one share page lazily loads up to 500
   covers against 60 a minute; the link's 128-bit token is the defence, and
   the page itself, `/share/{token}`, is still charged. **Sign-in has its own bucket:** `POST /login`, `POST /setup` and
   `POST /join/…` (an invite can create an account) charge a `login:` bucket of 10 a minute keyed on the client's IPv4 address
   or IPv6 /64, and not the per-IP bucket, so browsing cannot lock a user out
   of signing in and an IPv6 client cannot rotate addresses inside its /64. The client IP is `request.client`, and the only header that picks a bucket
   is `Authorization`, on `/api/v1/` only: a bearer credential there
   draws on its own bucket, keyed on a hash of the credential as the auth
   branch parses it (60 a minute), while the IP bucket is checked but not
   charged; a request the auth branch refuses with `401` is then charged to
   the IP, so rotating random tokens escapes nothing. The limiter never holds
   a raw token. Behind a trusted proxy the client IP is the one the
   outermost ProxyHeaders stage rewrote from `X-Forwarded-For`, so each real
   client gets its own bucket.
   **Paced reads have their own bucket** (`PACED_READS`): `GET
   /api/audits/summary`, `GET /api/shelf-fill/summary`, `GET
   /api/covers/review/next` (Cover Review's Skip) and `GET
   /api/items/{id}/cover-thumbnail` (the music artwork choices). A page repeats
   each of them, one per scan, per Skip or per image. One row is a `POST` that
   writes nothing: `POST /api/page-check`, which a plain form asks before it goes
   out. So the question never takes the last slot that the save needs. Each row is
   its own bucket per IP at 60 a minute, so a scan session cannot starve the rest of the UI,
   and the UI cannot starve the scan. A row is not an exemption. The limiter
   runs before Auth, so an exempt path could be looped at line rate by a
   client without a session, and each request would pay for Auth's session
   lookup. A bucket per row costs one dict key.
   **Every `429` the limiter makes carries `Retry-After`:** the whole
   seconds until the bucket has room, rounded up, never above 60. A bearer refusal waits for the later
   of its token bucket and the IP bucket. An htmx request gets an empty body
   and an `HX-Trigger` `shelfRefused` event of kind `rate`, with
   `retry_after`. A progress stream gets an error frame instead of a `429`,
   described next. Any other caller, and every bearer, gets the plain-text
   `Rate limit exceeded`.
   **A refused stream gets `200` and one error frame.** A page cannot read the
   status or body of a refused `EventSource`. `auth.is_stream_request` is the
   one rule for the limit, sign-in, no-library, proxy and role refusals: a
   `GET` under `/api/`, but not `/api/v1`, whose `Accept` names
   `text/event-stream`. The header alone is too wide, because a refused write
   must never read as `200`. The rule comes before the htmx one, so a request
   with both gets the frame. The limiter's frame has no `Retry-After`, so the
   wait is in its sentence. A bearer and a sign-in never get the frame.
   **For an htmx request, the server sends what was refused, and the page
   says it.** RateLimit and BodyLimit both sit outside Auth, which sets the
   user's language. The one exception is the stream frame: the limiter words it
   in the browser's language, from `Accept-Language`, and does not ask Auth,
   because that costs the session lookup a refusal here avoids. `static/js/app.js` words
   the event from the page's own catalog ("Too many requests — try again in
   N s"). A repeat of a refusal whose notice is still up renews that
   notice: it is lifted above any dialog opened since, takes the new wait,
   and starts its 8 seconds again. A repeat is the same
   deadline, within 2 seconds, for `rate`, and the same size cap for `body`.
   A burst shows one toast, and a second bucket's different wait still shows
   its own. Once the notice has gone, a repeat raises a new one. A lost reply
   follows the same rule. The event's fixed `"target": "body"` makes htmx dispatch
   it on `document.body`, so the toast still shows when a swap has removed
   the control that sent the request.
   **Auth sends the same event, of kind `access`,** with its `403` to `/api`
   and htmx requests when the user is in no library or a proxy sign-in is
   refused. The `403` keeps its plain text, which other clients read, and a
   page navigation gets the notice page without the event. A stream gets the
   error frame instead, with no event. Every repeat of
   `access` renews the one notice. htmx reads `HX-Trigger` itself; for a plain
   `fetch`, `app.js` wraps `window.fetch` and raises the event from a `403`
   that carries it, then hands the caller the same unread response. The same
   wrapper names the page's owner on every write to Shelf itself
   ([*Managed readers and Reading as*](#managed-readers-and-reading-as)).
   **Any other refusal of an htmx press is worded by `app.js`.** htmx swaps no
   4xx or 5xx, so without this the press would seem to do nothing. The listener
   speaks only for what a person started (`sentByAPress`): a click, a submit, or a
   changed control. On a GET a change counts only when the changed control sent the
   request itself, as every Browse filter does, so the label count, which listens to
   its form, stays quiet. So do polls, parts that load with the page and searches
   while typing. The same words again renew the notice that is still up; other words
   get their own. It leaves alone an answer with `HX-Trigger`, `HX-Redirect` or
   `HX-Refresh` (the `409` for a page of another person or library, which another
   listener in `app.js` words), and the barcode forms, which say "Scan failed"
   themselves. The
   words are the server's own when it sent a short sentence with a 4xx other than
   `403`; everything else gets one general sentence. It sits on the request's own
   XHR, as the lost reply does, because htmx reports an error on the pressed
   control only, and another swap may have removed that. A lost reply speaks for
   every verb but GET, and for a GET by the same `sentByAPress`: the cover picker
   and a filter say so, a search and a poll do not. A route whose sentence
   matters still sends its own `HX-Trigger`.
   **A sign-in over its limit is not refused by the limiter.** It sets
   `request.state.rate_limited` to the wait and calls the route.
   `/login`, `/setup` and `/join/…` check the flag before any bcrypt work,
   and render their own page at `429` with `Retry-After`
   (`auth_routes.rate_limited`). The sign-in form, the setup form and the
   invite's signup and Accept forms come back with "Too many attempts — try
   again in N s". An invite page with no form (invalid, already a member)
   shows no wait, because waiting changes nothing. **The fail-closed guard**
   (`_guard_rate_limited`) holds the invariant that nothing signs in
   through a full bucket, even when a route forgets the flag: any answer but
   `429` is replaced by the plain refusal, `Set-Cookie` included. A route's
   own `429` page is kept, minus every `Set-Cookie`, because Auth may add a
   sliding refresh or a proxy CSRF top-up after the route returns, and no
   refusal sets an auth cookie.
4. **Auth** — under `/api/v1/` a request carrying an `Authorization` header
   takes the **bearer branch** first: only a valid `Bearer` token passes
   (`api_tokens.resolve`), as its user capped at viewer (at member for a
   token made with **Allow changes**), and the cookie is ignored. Only such a
   token passes a `POST`. For a `GET` or `HEAD` the branch also sets
   `household.current_public`, so the request's connections read no
   [private item](#item-visibility) whatever the token owner's role: the
   viewer cap lives in the user dict, and the scope does not read that dict.
   A write from a token that may not make it answers `403` JSON. A bad or
   revoked token, or another scheme, answers `401` JSON with
   `WWW-Authenticate: Bearer`, never a redirect, and so does a `/api/v1/`
   request with neither header nor session. The bearer branch skips the
   `/setup` and `/login` redirects and the sliding refresh (a cookie minted
   from the capped user would demote the session). **A bearer token
   authenticates only under `/api/v1/`, never above member, and writes only
   when it was made to**; on
   every other path the header is not read. Outside `/api/v1/`, identity
   comes from `auth.identify`: the trusted proxy's header when
   [proxy sign-in](#proxy-sign-in) is on and the request came from that proxy,
   else the session cookie. Auth records which one in `request.state.auth_via`
   (`"proxy"`, `"cookie"`, `"bearer"` or `None`). One function, `_set_request_state`,
   writes every value Auth leaves on a request, for the bearer branch too, so
   code that a page and `/api/v1` share never meets a missing one
   (`tests/test_api_v1_bearer_state.py`). Otherwise: JWT in an HTTP-only
   cookie, `Secure` only when `request.url.scheme` is `https`; redirects to
   `/setup` when
   no users exist, `/login` when unauthenticated (`/login?next=<word>` from
   `/start` and a location's page, a 401 with `HX-Redirect` for htmx, and an
   error frame for a stream, see
   *Where a sign-in returns to* below); sliding refresh past the
   token's half-life, except on a response whose route already set or cleared
   the session cookie (sign-out, a password change), which the refresh would
   otherwise undo. Identity is read from the `users` row on every request,
   and the role from the user's `household_members` row for the **active
   library** (`auth.resolve_memberships`; see *Households*): the JWT proves the
   session and does not carry either, so a token whose version or username no
   longer matches the row is no session, a role change applies on the next
   request with no sign-out, and a refreshed token is minted from the row.
   **A `managed` row never signs in, at any resolve site** (see
   [*Managed readers and Reading as*](#managed-readers-and-reading-as) below). Library routes are gated with `require_role` (`admin` / `editor` /
   `viewer`, the active library's owner / member / viewer), instance routes
   with `require_server_admin`, and the Settings page with
   `require_settings_access` (either). A role refusal is a `403` with
   `HX-Redirect` for htmx (the page that opens says why, `next_page.say`), a `303` to `/browse` outside `/api/`, and under
   `/api/` a `303` to Home for a plain form or a link (it asks for `text/html`, and
   `Sec-Fetch-Mode`, if sent, is `navigate`) and a plain `403 Forbidden` for every other
   client. The page after a refused form says why too. A script words the bare `403` with
   `refusalSentence` (`app.js`), and the error frame for a stream. Session length is
   `SHELF_SESSION_DAYS` (default 7). The session cookie stays
   `SameSite=Strict`, so a browser withholds it on a navigation that starts on
   another site. A cross-site **page** navigation without a session (`GET`,
   `Sec-Fetch-Mode: navigate`, `Sec-Fetch-Site: cross-site`) therefore gets one
   bare HTML page (`200`) with `Refresh: 0` to the same path, which the browser re-requests
   same-origin with the cookie; `/login` itself included. Never on `/api/`:
   the GET event streams there (Hardcover export and import, synopsis
   backfill, series lookup, cover bulk retry, Komga / Kavita / RomM / Audiobookshelf sync, valuation)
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
   On the way out, Auth adds `Cache-Control: no-store` to a signed-in
   `text/html` response whose route set no `Cache-Control` of its own, so Back
   after a sign-out cannot show a library page. Signed-out pages, JSON, static
   files and covers are unchanged. The service worker's copy of `/store` is in
   the Cache API, which ignores the header.
   Auth also opens the request's **household scope** (see *Households*
   below): its first statement clears the `current_household`,
   `current_user`, `current_actor` and `current_public` contextvars, and once
   the user resolves it sets the active library and the scope user: the
   signed-in user, or a managed reader they guard when the
   `shelf_reading_as` cookie names one (see
   [*Managed readers and Reading as*](#managed-readers-and-reading-as)). A signed-in user
   with no membership gets `403` everywhere but the auth paths (`/logout`
   stays reachable) and `/join/`: a page navigation gets the standalone
   `no_library.html` page, in the user's saved language; a stream gets the
   error frame, in that language too; any other `/api/` or htmx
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
   changes it; `null` is refused). Under `/api/v1/` this stage's refusals are
   JSON, elsewhere plain text. With neither header — a script or
   `curl` — the token check alone applies. A `/api/v1` request with an
   `Authorization` header passes the gate but skips the token check: Auth has
   already decided by the bearer and ignored every cookie, so there is nothing
   a forged request could borrow. `SameSite=Strict`
   does not do this job: a sibling subdomain or another port on the same host
   is the *same site*, sends the session cookie, and can read or plant
   `csrf_token`. The gate sits inside Auth, so an anonymous request to a
   protected path still gets Auth's answer first: the redirect, htmx's `401` or
   a stream's error frame. A request over its limit is answered earlier still,
   by RateLimit. Then the token: an
   `X-CSRF-Token` header (HTMX, fetch) or `_csrf` form field must match the
   `csrf_token` cookie on mutating requests outside the skip paths.

**The browser's scheme is `request.url.scheme`, and only that.** The outermost
ProxyHeaders stage sets it from `X-Forwarded-Proto`, but only for peers listed in `SHELF_TRUST_PROXY`
(or `127.0.0.1` when unset); from any other peer the header is ignored. The
cookie's `Secure` flag and HSTS both key off it, so they are right under the
built-in TLS listener, behind a trusted TLS proxy with `SHELF_TLS=off`, and on
plain HTTP alike. There is deliberately no second switch for either. Anything else that needs the
browser-facing scheme, such as OIDC redirect URIs (#89), must use the same rule.

Routes live in `app/routers/`, one module per feature. Pages render full
templates; HTMX endpoints render fragments from `app/templates/fragments/`.
`TemplateResponse` is wrapped to inject `user`, `nav_tabs`, `trash_nag`,
`borrow_nav`, `household` (the active library, with a translatable `role_label`),
`households` (every membership), `reading_as`, `readers_nav` and `bell` into
every context (`reading_as` and `readers_nav` under *Managed readers and
Reading as*, below).
`household` and `households` are built
from the user dict Auth already resolved, with no second query and no Jinja
global, and are `None` and `[]` with no library. `trash_nag` is the owner's
Trash banner state, per library: the wrapper checks the role **before** any
service call, so a non-owner render runs no Trash code and no query, and an owner render reads `trash.expired_count()`'s
one-hour module cache. A failed read means no banner for that render, never a
failed page; `base.html` guards on `{% if trash_nag %}`, so a hand-built
environment without the key still renders.

`borrow_nav` (`_BorrowNav` in `app/main.py`) is the account menu's
borrow-request state, the second per-render nav read beside `_trash_nag`, and
built the same way: from the user dict, role first. It is **lazy**: building
it runs no query, and its two properties share one `_load()`, so a render
that reads either or both opens at most one connection, and a fragment
without the account menu pays nothing. `.pending` is the count of requests
the active library can act on (`borrow_requests.pending_count`, one `COUNT`
over `borrow_requests_live`); it is 0 with no query unless the active role is
`admin` or `editor` and Lending is on. `.borrowing` decides the menu's
**Borrowing** link: false with Lending off, true with no query for a viewer or
for a user in more than one library, and otherwise
`borrow_requests.has_borrowing_rows` (a request by the user or a borrower
linked to them) or `borrowings.has_open`, read on the same connection as the count. So a viewer's
render runs no query, and an owner's or member's render of the account menu
opens one connection for at most three statements. Neither value is cached (G13) or a Jinja global (G92). A failed read
logs one warning and answers 0 and false: a count never fails a page.

`bell` (`_NoticeBell`, same file) is the header's notice bell, and lazy in the
same way. The rules are `app/services/notices.py`. `.shown` asks the role and
the feature flags, with no query of its own; it is false for a viewer who is
not a server admin, and while reading as a managed reader, because opening the
bell marks the guardian's notices as seen. `.new` decides the dot on one
connection per full page: `notices.has_new` stops at the first notice that is
new, in the order requests, overdue loans, borrowed items due soon or overdue, lent loans due soon, an update of Shelf, a newer version,
price drops, new volumes.
Trash and missing covers are never asked, since they never light it. Two reads
are shaped for this. `price_alerts.recent_drops` starts from the wishlist and
walks `idx_price_history_item`. `release_radar.iter_recent` looks up one series
at a time and stops at the first volume that counts; `visible_rows` looks up
every watched series and must not run on a page load. There is no cache: with
everything seen a page of a 5,000-item library pays about 4 ms, half of it for
opening the connection, and a cache would have to be cleared for each person by
every writer of a loan, a request, a price or an announcement. A failed read logs one warning and gives no dot.

"Shelf was updated to" is worked out like the rest: `release_notes.updated_from()`
names an earlier version, and this server admin has not opened the version page
since. The page tells that with `POST /settings/version/seen`, which htmx sends once
the page is open, because a GET must not write. It does so only while the notice
stands, and never while reading as someone.

`POST /api/notices/open` returns the list and marks it as seen in one
`BEGIN IMMEDIATE`. It is a POST because a GET must not write, and because a GET
followed by a POST could mark a notice that arrived in between and was never
shown. The page posts the library it was drawn for; another active library
writes nothing. The notices are derived on each opening and stored nowhere, so
one goes when its cause goes. What each person has seen is two `user_settings`
keys (*Data*, below).

### The installed app's start page

`GET /start` (`app/routers/pages.py`, any role) is the address the installed app
opens. It answers `303` to the user's chosen page with `Cache-Control: no-store`.
`app/start_page.py` holds the choices: `store`, `home`, `browse` and `scan`. The
stored value (`user_settings.start_page`) is a name, never an address.
`start_page.resolve` returns the stored name if it is open to the user, else
`store` if that is open, else `home`. An unknown value counts as not set. A launch
never writes the row, so a choice that is closed in one library works again in
another. The role and feature rules come from `NAV_TABS` through `nav.tab_open`,
so there is no second list to keep in step. A tab an admin only hid counts as
open, because its route still serves.

### Where a sign-in returns to

Two pages come back after a sign-in. Without a session, `GET /start` redirects
to `/login?next=start`, and `GET /location/7` to `/login?next=location-7`. The
form carries the word through failed and rate-limited attempts, and a successful
sign-in goes to the page it stands for. `app/sign_in_return.py` holds both
directions: `word_for` (path to word) is called by Auth, `landing` (word to
path) by `auth_routes.py`.

**`next` is one of two forms, `start` or `location-<id>`, and never an
address**, so it cannot become an open redirect. The id is 1 to 19 ASCII digits
with no leading zero, and at most SQLite's largest integer. The word and the
path are each built from the matched digits, never from the request's own text.
Any other value lands on `/`. Whether the location exists is not looked up, so
the sign-in page says the same for every number. Every other page, the sheet at
`/location/{id}/labels` included, still redirects to a bare `/login`, and that
sign-in ends on `/`.

**A request from htmx is told to leave the page instead.** Without a session,
Auth answers any request with an `HX-Request` header (a stream request aside),
whatever its method, with
401, `HX-Redirect: /login` and no body (`auth.auth_required_response`). htmx
would follow a 303 and paste the sign-in page into the page on screen. This
answer never carries a `next` word, because the path is a fragment's and not
the page's. A page load and a `fetch()` without that header still get the 303.
The item edit form and the tags of an item or a series are marked
`data-keep-signed-out`: for them, `app.js` refuses the
401 at `htmx:beforeOnLoad`, so the page stays with what was typed, and says why.
It does the same with the 403 and `HX-Redirect` of a role gate, when the role was
taken away while the form was open.

**A stream is told why.** Without a session, a stream request
(`auth.is_stream_request`) gets `200` and one error frame that says to sign in
in another tab and try again. The page stays where it is, with anything typed
on it. The frame is in the browser's language.

### Proxy sign-in

`SHELF_TRUSTED_PROXY_AUTH` (off by default) lets an authenticating proxy
(Authelia, Authentik) name the user in a header, `SHELF_PROXY_AUTH_HEADER`
(default `Remote-User`). The settings live in `app/proxy_trust.py`
(`settings()`); the one resolver is `auth.identify`, called by Auth and by
`/join/`, which Auth skips. `auth.from_proxy_peer` is the test every route
uses: proxy sign-in is on **and** `scope["shelf.peer_trusted"]` is true.

**It turns on only when every condition holds**, checked once per start by
`proxy_trust.startup_report()`, which logs the verdict:

- `SHELF_TRUST_PROXY` is set explicitly, is not `*`, and every entry is a
  single host address (a network is allowed only at `/32` or `/128`). Each
  listed address can name any user, so a network would hand that to every
  host in it, and a direct client inside it is indistinguishable from the
  proxy by its socket address.
- The header name is an RFC 7230 token and is not a credential, forwarding or
  request-control header (`Authorization`, `Cookie`, `Host`, `Forwarded`,
  `Origin`, `X-CSRF-Token`, `X-Forwarded-*`, `Sec-*`).

Otherwise the feature stays off, with one start-up error naming the reason;
Shelf still starts.

**Per request, from the trusted proxy,** the header alone decides
(`proxy_trust.read_header`). It must appear exactly once (`getlist`, not
`get`, which would hide a repeat) and hold, once trimmed, 1–64 characters with
no comma and no control character; anything else is treated as no header. A
valid value must name an existing `users` row (`COLLATE NOCASE`); no row is
ever created. A server admin is refused unless `SHELF_PROXY_AUTH_ADMINS` is
on. Memberships, the active library and the role then come from
`resolve_memberships`, exactly as on the cookie path: the header names an
identity and grants nothing.

| Request | Proxy sign-in on |
|---|---|
| Trusted proxy, valid header for an allowed account | That account, `auth_via = "proxy"`. The cookie is not read. No JWT is minted and there is no sliding refresh, so the header is re-read on every request |
| Trusted proxy, no header, or a duplicated or malformed one | Anonymous. The cookie is **not** honoured, so a proxy path that skips authentication cannot hand over a stale session |
| Trusted proxy, valid header for an unknown user or a server admin without the opt-in | `403`: `proxy_notice.html` on a navigation, plain English text on `/api/` and htmx. A stream gets `200` and an error frame, in the browser's language. After the zero-user `/setup` redirect, so a fresh install still reaches the wizard |
| Any other peer | Unchanged: the header is never read, the cookie and password login work as before. This is the break-glass |
| `/api/v1/`, any peer | Unchanged: bearer token or cookie. The header is never read |

**Around it:**

- **No session cookie on this path.** `auth.set_auth_cookie` sets nothing
  when `from_proxy_peer` holds, so `/setup`, `/join/` and the account-edit
  re-mints cover it too.
- **CSRF still applies.** Under a header identity Auth tops up the
  `csrf_token` cookie when the browser has none, so the double-submit check
  has a token. It skips `/logout` and any response that already sets or
  deletes `csrf_token`.
- **`/login`** from the trusted proxy shows "Sign-in is handled by your
  proxy" with no form (`?local=1` changes nothing there), and `POST /login`
  answers `403` before any user lookup or bcrypt work.
- **`/logout`** under a header identity clears Shelf's cookies and shows the
  "Signed out of Shelf" notice, which also clears the device's Store data
  (*Store Mode*, under [Frontend](#frontend)); Shelf cannot end the proxy's session.
- **`/join/`** from the trusted proxy never offers or accepts signup. A
  header-signed-in user gets Accept as usual; a refused header gets the
  `403` notice, and no header gets the "handled by your proxy" page with
  `403`. The invite stays unspent.
- **Refusals are logged** by `proxy_trust.report_refusal`: one WARNING per
  socket peer and reason (`unknown_user`, `admin_not_allowed`, `duplicated`,
  `malformed`) per minute, with the name sanitised by `auth_routes._log_name`.
  It runs after `identify`'s DB block closes (G3).
- **Outside Docker, uvicorn needs `--no-proxy-headers`.** Without it uvicorn
  rewrites `scope["client"]` before PeerCapture runs. A request from an
  address uvicorn trusts (`127.0.0.1` by default) carrying
  `X-Forwarded-For: <the proxy's address>` is then captured as coming from
  the proxy, and its header is believed.

### Managed readers and Reading as

A **managed reader** is a `users` row with `managed = 1`: a person with a
reading history and no sign-in (a child), who belongs to exactly one library
as a `viewer`. Its `username` is an internal `~reader-<hex>` value no screen
shows (the nickname is `display_name`), and its `password` is a valid bcrypt
hash of random bytes that were thrown away, so `bcrypt.checkpw` on it never
raises. The adults who may act for it are explicit `reader_guardians` rows,
never inferred from membership (see *Households* and *Data*). Every rule about
readers and guardians — who may create, rename, promote or delete a reader,
who may add or remove a guardian — lives in `app/services/guardians.py`.

**The invariant: a `managed` row never signs in, at any resolve site.** Each
refusal comes before any credential is checked:

| path | resolve site | refusal |
|---|---|---|
| password login | `auth_routes.login` | treated as an unknown username: the same dummy bcrypt check, the same log line and the same 401 text, so a probe cannot tell a reader exists |
| session cookie | `auth.get_current_user` | `None`, as for a stale `token_version` |
| proxy header | `auth.identify` | `refused("unknown_user")`, the existing reason, before the server-admin test; `/join/` resolves through `identify` and is covered by it |
| API bearer token | `api_tokens.resolve` | `AND u.managed = 0` on the join, so no token of a reader ever resolves |

`identities.find_user`, the lookup OIDC sign-in (#89) will use, returns no
match for a managed row. No credential writer gives one a password: the
server admin's reset (`POST /api/users/{id}/password`) and the CLI's
`reset-password` both refuse it, as does `set_server_admin`. The membership
writers (`set_role`, `remove_member`, `set_wishlist_access`) answer a managed
id as an unknown member, and `add_member` refuses a reader that already has a
membership. `membership.members()` (the Members list) and the Libraries
card's member count leave managed rows out, and `hardcover_sync_users` skips
them. `membership.delete_household`'s `HasMembers` still counts them, so a
library holding a reader refuses deletion though its Members list is empty.
**Promotion** (`guardians.promote`) is the one way out: in one transaction it
sets a username and password, clears `managed`, bumps `token_version` and
deletes the reader's guardian rows. The id is unchanged, so every read, goal
and journal entry stays. It also stores `count_shared_reads = 1` when the
reader has no choice stored, because the default depends on `managed` and the
reader's counts must not change (see *Personal state*).

**The invariant: the scope user is the signed-in user, or a reader they
guard, and only `AuthMiddleware` sets it for a request.** One service opens
connections in a reader's scope itself: `finish_together`, through
`household.acting_scope`, after `guardians.guarded_by` has named the reader,
and it checks the guardian row again under the lock (see *Personal state*). A
guardian picks a reader from
the account menu, which posts to `POST /reading-as` (`app/routers/readers.py`,
`require_role("viewer")` plus `guardians.is_guardian`; anything else, an
unknown id and another library's reader alike, is `404`). That sets the
`shelf_reading_as` cookie, whose value is the reader's id: a session cookie,
`SameSite=Strict`, `Secure` following the scheme, path `BASE_PATH or "/"`,
and deliberately **not** `HttpOnly`, because the page script compares it
(below). It grants nothing. On every request, right after Auth sets
`household.current_user` to the signed-in user, it reads the cookie with
`auth.read_cookie` and, when present, asks `guardians.acting_reader` on one
scoped connection: the value must be a positive integer that fits SQLite, the
row must be managed, and a `reader_guardians_live` row must join it to the
signed-in user in the active library. A match sets `current_user` to the
reader, `current_actor` to the guardian and `request.state.reading_as` to
`{"id", "name"}`. No match leaves the scope alone, and the response deletes
the cookie, unless the route already set or deleted it. So a forged value, a
removed guardian row, a promoted or deleted reader, or a reader of a library
switched away from is ignored and cleared on the next request. Login, logout
and a library switch clear the cookie too.

- **What is never touched:** `request.state.user`, the gate role and
  `auth_via` stay the signed-in person's. The reader's viewer role never
  narrows what the adult can do, and the adult's role never widens the
  reader.
- **Where it is never honoured:** the bearer branch (`/api/v1` runs as the
  token's owner) and the `_SKIP_AUTH_PREFIXES` paths, so a share page never
  has an acting reader. Background loops scope with explicit `user_scope(uid)`,
  which clears the actor for its block.
- **`_scope.actor_id` carries the signed-in person.** It is NULL unless a
  reader is in play; `household.ACTOR_SQL`, `(SELECT COALESCE(actor_id,
  user_id) FROM temp._scope)`, and `household.actor(conn)` fall back to the
  scope user, so with no reader every statement reads as before. What is the
  person's own rather than the reader's reads the actor: the audit columns
  (`borrow_requests.decided_by`, Shelf Fill's `started_by` and
  `scanned_by`), saved searches (`saved_searches_live`), gift claims
  (`wishlist_claims_live`), the role that decides `sees_private` (so an owner
  reading as a child keeps every private item; see *Item visibility*), and
  `membership.is_current_member_library`'s re-check of a library-keyed form,
  and `membership.actor_is_member`, the same check under the write lock for
  reads, reading status, finishes, ratings and journal entries.
  Reading state stays on the scope user: the personal columns of
  `items_live`, `user_reads_live`, `reading_entries_live`,
  `user_up_next_live`, the reading goal and every reading write. Account-level
  settings are keyed on `user["id"]`, not the scope, and stay the adult's.
- **A write from a page of another person or library is refused, on every page.** All
  tabs share one sign-in, one active library and one reading-as cookie, so a page can
  be older than any of them. `base.html` names what it was drawn for in two meta tags:
  `shelf-page-owner`, `library:person:reader` (`auth.page_owner()`, put into every
  context by the template wrapper as `page_drawn_for`), and `shelf-reading-as`, the
  reader's id or empty. They are in the head, which no swap replaces, so a fragment
  loaded later under another session cannot give an old page a new owner. Each sender
  reads them in one place:
  - htmx: the `htmx:configRequest` hook in `static/js/csrf.js` sends
    `X-Shelf-Page-Owner` and `X-Shelf-Reading-As` with every write.
  - `fetch`: the `window.fetch` wrapper in `static/js/app.js` adds both headers to
    every write to Shelf's own origin, so a caller cannot forget them.
  - Event streams: `shelfStream()` in `csrf.js` puts `page_owner=` in the address,
    because an `EventSource` sends no header of ours. `make check-csrf` refuses a
    stream opened any other way.
  - Plain forms: `page_owner=` in the address when the form goes out, after the
    question below. The item edit form is not one of them: htmx sends it, with both
    headers. It still carries `reading_as=` in its address.

  Auth compares the values with the person, reader and library it resolved, before
  the route runs: on an unsafe method, and on a `GET` that accepts
  `text/event-stream` (the page owner only). It reads headers and the query, never the
  body. A mismatch is answered in the caller's shape: htmx gets `409` with the
  sentence as text and `HX-Refresh: true`; `fetch` gets `409` with JSON (`message`); a
  stream gets `200` and one error frame, since an `EventSource` hides a 4xx; a
  navigation gets `409` with the notice page `reading_as_stale.html`. **The values can
  only refuse.** A right one grants nothing, and none at all behaves as before: the
  API, Store Mode and a page opened before an upgrade send none. `POST /reading-as`
  and `/logout` are exempt. No other `GET` is compared here; the portable archive
  download checks its own `reading_as=` word (`auth.require_reading_as_match`).
- **The page stays after that refusal.** `app.js` never follows the `HX-Refresh`; the
  header is only the mark by which it knows this `409`. It shows the sentence, and a
  repeat renews the notice that is up. A page opened before the upgrade that brought
  this still reloads.
- **A plain form asks before it leaves the page**, because the browser shows the answer
  to it as a new page and the typed text would be gone. A `submit` listener on `window`
  in `csrf.js`, after all others, holds a same-origin POST form back and sends
  `POST /api/page-check` (viewer, no body, writes nothing, `204`), which passes the same
  middleware as the form will. A `409`, or a `401` or redirect for a signed-out person,
  keeps the page and says why. Any other answer, or none within 4 seconds, lets the form
  go out, so the question never stops a save by a fault of its own. A change between
  question and form still meets the middleware, and gets the notice page. Every such
  form gets the CSRF token of that moment, so a page opened before the same person
  signed in again can still save. Forms marked `data-any-owner` skip the question and
  name no owner: switch library, reading as and back, and sign out are the ways out of
  such a page. A form that another listener handles is left alone.
- **The magazine card names its own owner.** Its confirm form has a `page_owner=` query
  word in its address as well: search, **Use result** and a refused confirm redraw that
  card, and each hands on the owner of the first one.
- **A tab redraws itself after a reading-as switch.** `app.js` compares the
  `shelf-reading-as` tag with the cookie on `pageshow` and `visibilitychange` and
  reloads once when they differ, so a tab left open for the other person redraws before
  it is used. The new page says why, with the page flash of `app.js`. The item edit
  form is not reloaded once something was changed in it: the page says so, and the server
  refuses a save until the person has switched back. Nor does it happen on Scan and Shelf Fill while unsent scans exist only
  in the page's memory (see the scan queue under Frontend).
- **The page says who.** The template wrapper adds `reading_as` and a lazy
  `readers_nav` (built like `borrow_nav`: one query, only when a template
  reads it) listing `guardians.guarded_by` for the signed-in person in the
  active library. The account menu's **Reading as** group renders from it,
  and `fragments/reading_as_banner.html`, included in `base.html`, names the
  reader on every page drawn in the normal layout with a **Back to me** form.
  Store Mode has its own layout and no banner.
- **Per-login integrations are refused while reading as.** The Hardcover
  token is the signed-in user's and the item state is the reader's, so
  `auth.require_self` refuses `POST /api/hardcover/push/{item_id}` in its
  own refusal shape (`403 {ok: false, message}`) and the two Hardcover
  streams (export, import) with `200 text/event-stream` and one error frame,
  since an `EventSource` hides a 4xx; the controls are hidden (the item
  page's push, and `hc_streams` on the Account page and the Settings
  Integrations card). A reading-state change made while reading as pushes
  nothing to Hardcover. `require_self` also refuses the one-shot
  `POST /api/import/archive`, which has no preview to name the person it
  would land on; the plan/apply pair below does.
- **The portable archive follows the scope.** An export carries the scope
  user's reading state and an import lands on it, the archive's existing
  "one person's history" contract. The plan response carries `reading_as`,
  the reader's name or `null`, which the Data card's preview shows. The saved
  plan records the scope user it was drawn for (`drawn_for`), and `/apply`
  refuses, writing nothing and leaving the upload staged, when the applying
  connection's scope user differs or the staged plan records none. The
  staged upload's owner stays the signed-in user, so staging eviction stays
  per person.
- **The reader management routes** live under `/api/library/readers`
  (`require_role("editor")` plus the guardian rule, re-checked under
  `BEGIN IMMEDIATE`). Their card renders on the Sharing page (owners) and on
  `GET /library/readers` (owners and members). A successful write that changes
  what the menu, banner or Members show answers `HX-Refresh: true`, and clears
  `shelf_reading_as` when it acted on the active reader (promote, delete,
  removing yourself).
- **At request grain.** Removing a guardian row ends that person's access
  on their next request; a request already admitted completes.

**What follows the reader.** Every use of the scope user and the actor,
and every route that reads `user["id"]` or `request.state.user`, is in one of
three classes. `tests/test_reading_as_follows.py` pins each row over HTTP
with the cookie set.

| class | what | how |
|---|---|---|
| follows the reader | reading status, dates and rating (item page, Browse, the quick-rate scan mode), reads (add, edit, delete), journal entries (including Home's **Update**), Up Next, the reading goal (`reading_goal.<library>.<year>` is the reader's row) | the personal columns of `items_live`, `user_reads_live`, `reading_entries_live` and `user_up_next_live`, keyed on `SCOPE_USER_SQL`; the goal through `reading_goals`, which reads and writes `household.scope_user()`'s setting |
| follows the reader | whether shared reads count (`count_shared_reads`) | `shared_reads`, which reads the read's own user and writes `household.scope_user()`'s setting |
| follows the reader | Home, Stats, the wrap-up, the Journal page, the Up Next page, the next-volume line on the Series pages and the Trip list's suggestions show the reader's reading and none of the guardian's | the same views |
| follows the reader | a CSV import's reading fields; a portable-archive export (the reader's reads and journal, none of the guardian's) and a plan/apply import (onto the reader, refused for a different person) | `items_csv`, `archive_export` and `archive_apply` read the scope user (`SCOPE_USER_SQL`, `household.scope_user()`) |
| stays the guardian's | loans (`checkouts.lent_by`, `borrowings.recorded_by`), share links and invites (`created_by`), borrow requests (`requester_id`, `decided_by`), Shelf Fill (`started_by`, `scanned_by`), gift claims, saved searches | `user["id"]` from `request.state.user`, or `ACTOR_SQL` / `household.actor()` |
| stays the guardian's | who **Record a finish** offers and may record for; the reads go to the people ticked, and the history drawn afterwards is the reader's | `household.actor()` in `finish_together` |
| stays the guardian's | dismissing the card about a newer Shelf (`POST /settings/version/dismiss`); Home does not show the card while reading as | `request.state.user["id"]` in `version_page` |
| stays the guardian's | the Account page and every `/api/account/*` write (profile, password, language, tokens, Hardcover token, Audiobookshelf key, notification URL, finished sharing), the app start page, the theme | `user["id"]`, never the scope |
| stays the guardian's | the Audiobookshelf finished-listens import on the Account page, and the cross-library reads (search elsewhere, Store Mode's other-library codes) | they open their own connections under `user_scope(user["id"])`, which clears the actor |
| stays the guardian's | who the **Finished by** line is shown to | `ACTOR_SQL` in `finished_by_live` |
| stays the guardian's | the role every gate checks, and the role that decides `sees_private` | `request.state.user`; the actor's membership |
| refused while reading as | `POST /api/hardcover/push/{item_id}`, `GET /api/hardcover/export/stream`, `GET /api/hardcover/import/stream`, `POST /api/import/archive` | `auth.require_self` |
| refused while reading as | a write whose `X-Shelf-Reading-As` or `X-Shelf-Page-Owner` marker names another person or library, and an event stream whose `page_owner=` does | `AuthMiddleware`, `409` (a stream: `200` and one error frame) |

**History stays private.** An owner who is not a guardian cannot set the
cookie (`POST /reading-as` answers `404`), and the Readers card lists names
and guardians only, so no route shows them a reader's reads. There is one
exception to a private history: `finished_by_live` shows that a person finished
an item, never a read, to the library's owners and members, and only for a person
who turned it on. A managed reader cannot.

### The `/api/v1` surface

**Only `/api/v1` is a contract; other `/api/` routes may change in any
release.** They are the UI's HTMX endpoints and answer HTML fragments.
`app/routers/api_v1.py` holds the versioned JSON routes — `stats`, `items`,
`items/{id}`, `items/{id}/cover`, `loans`, `series`, `upcoming` and
`openapi.json` — and `api_v1_write.py` what a companion app needs to make
changes: `POST` `scan`, `items/{id}/lend` and `items/{id}/return`, and the reads
`borrowers`, `locations` and `token`. Every read answers `GET`+`HEAD`. All are
`no-store`, each gated by role, then
`api`, then the feature that owns its data (listed in that feature's
`routes`, so the registry lints see it). The bearer branch of `AuthMiddleware`
reads a token on this prefix and nowhere else (G117). Every route declares a
`response_model`, except the cover route, which serves bytes and is the one
pinned exemption; `tests/test_api_v1_contract.py` pins every model's field set
to the additive-only promise in `docs/API.md`.

**A v1 write runs the Scan page's handler.** The write routes call
`items.scan_isbn` and the lend and return handlers of `items_scan_modes`, and
turn the scan card's context into JSON, so the page and the API cannot drift
apart. A card from another template, or one that asks for a choice, is
`needs_choice`: nothing was filed. The API has its own words where the card's
point at the page (`_MESSAGES`).

**`services/private_guard.py` keeps a token off private items.** A write has to
see a private item, or a scan of one would file a second copy, so the scope does
not hide it (see [*Item visibility*](#item-visibility)). The guard works where a
row is written, because a scan finds items by more routes than their barcode.
Inside `refusing_private_writes()` every connection carries TEMP triggers that
roll back a write to a private item, or to a row of any table with an `item_id`
that names one; only the scan log is left out. They also mark the refusal, so a
handler that catches the error cannot hide it. The route then answers *Already
in the library* with no id, title or authors, and asks `is_private` again about
any item a card names. Where a private item and another one hold the same code,
the reads that find an item by its code take the other one
(`private_guard.prefer_shared`), so a token can still act on it. A cookie session is not guarded: its person may see the
item. The links between two items (`item_links`) have no `item_id` and are not
guarded: a scanned CD can still be linked to a private release of the same
work, which only owners and members see.

**Errors.** A v1 refusal in JSON has `ok`, `error` and `message`. The router's own
404 and 405 and the body parser's 400 get that shape in `http_error_handler`
(`app/main.py`) and keep their `detail`.

**One query per fact.** A v1 route never carries its own SQL for something a
page already reads. `app/services/browse_query.py` pages the Browse item set
for `/browse`, `/api/search` and `/api/v1/items` alike — so a new
`BrowseFilter` reaches all three, and the v1 list refuses (`422`) any query
key the registry does not name. Each of the three callers opens `BEGIN`
first, and `page` opens nothing itself, so the count and the rows (and the
menus, where the route reads them in the same block) describe one moment.
`q` also finds an item by an article in its contents
(`item_contents.condition`), except where the answer cannot name the article: v1
passes `contents=False`, and `cross_library.search` uses `browse_filters.item_search`.
The search text and the `best` sort are `app/services/word_search.py`: two SQL
functions that `get_db()` registers, so no index or schema object holds them
(a restore refuses the virtual tables FTS5 would need). `q` with no `sort` is
ranked in Browse only (`read_browse_values`); v1 and a saved search keep `newest`.
`app/services/series_list.py` serves `/series` (and its `q` search), each series' own page `/series/{name}`, and
`/api/v1/series`; `checkouts.get_open_loans` shares `OVERDUE_CONDITION`
with the overdue list and the stats count.

**One "today".** `app/services/local_day.py` is the one home for a day decided
in SQL. A stored moment is UTC, while a due date is a day in the server's own
time zone, so `TODAY` is `date('now', 'localtime')`, the same day as Python's
`date.today()`. `OVERDUE_CONDITION` compares a due date with it, and a copy
marked missing is stamped with it. `local_stamp(column)` moves a full stored
moment to local time, and leaves a date alone or plain text, which an imported
archive can hold, as it is. The wrap-ups and Stats' growth chart count an added
item in its month through it.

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
- **What a feature needs is in the registry.** `needs` is `""` (works at
  once), `"free"`, `"server"` or `"paid"`; `needs_text` is the sentence that
  says what is missing, and `setup_field` is the Settings tab and element id
  where it is entered. The three are set together. A row on the Features card
  shows the sentence and a **Set it up** button while the feature's
  `configured()` check is false. Valuation has `needs` and no such check, so
  its row shows neither.
- **The feature guide is core, so no feature gates it.**
  `app/routers/setup_guide.py` holds its three routes, all
  `require_server_admin()`: `GET /settings/guide` (the questions and the
  preview), `POST /settings/guide` (save) and `GET /settings/guide/done` (one
  first task). The questions are a GET form, so the answers live in the
  address and only the POST writes: one `set_feature_enabled` per feature the
  page showed, in one transaction. A feature the page did not show keeps its
  switch. The `own` answers go on to the last page in its address, to pick
  the optional keys it lists.
- **The guide's rules are tables.** `app/services/setup_guide.py` is pure: no
  I/O and no DB. `TASKS` maps each task to the features it turns on,
  `MEDIA_FEATURES` names the features that owning some media turns on, `BOUND`
  names those the third question never adds without the right media, and
  `OPTIONAL_KEYS` lists the keys that improve a media type and have no switch.
  `tests/test_setup_guide.py` fails when a registered feature is in neither
  `TASKS` nor `MEDIA_FEATURES`, so a new feature must be placed in one of them.
- **The version comes from the changelog that ships with the code.**
  `app/version.py` (standard library only) takes it from the first release
  heading in `CHANGELOG.md`, and calls the build a release only when the
  `RELEASE` file beside `app/` holds the matching tag. The publish workflow is
  the only thing that writes a tag there. Both files are read once and kept: the
  running code dates from the start, so a checkout pulled under a running server
  goes on showing what is running. A changelog that cannot be read means an
  unknown version and one warning, never a failed start.
- **The start-up step remembers which version ran before.** `lifespan` calls
  `release_notes.record_start()` after `init_db()`, because a warning is written
  to the database, and before the background tasks. Two server-wide `settings`
  rows hold the answer: `app_version` and `app_version_previous`. A different
  version moves the old one across and stores the new one in one transaction; the
  same version, or an unknown one, writes nothing. `updated_from()` claims an
  update only when `app_version` is the running version and the previous one is
  older. So a downgrade claims nothing, and neither does a restored backup until
  the next start.
- **The release notes are plain text, never HTML.** `GET /settings/version`
  (`app/routers/version_page.py`, `require_server_admin()`) lists the versions
  since the previous one: at least five, at most 50. `reduce_notes()` turns each
  into (kind, text) pairs without links, bold or code marks, and the template
  prints them with its normal escaping. Nothing is marked safe, and these notes
  need no network call. The link pattern must stay linear on hostile text, because
  the notes of newer versions come from outside.
- **Shelf asks for a newer version by itself only while a server admin has the
  daily check on. A press on Check now asks once, whatever the switch says.**
  `app/services/update_check.py` holds all of it: the rows, the one request, the
  validation and what the pages show. Four server-wide `settings` rows:
  `update_check` (only `1` is on; an absent row is off, so it is not a feature
  flag), `update_check_tried` (the time of the last attempt),
  `update_check_result` (`ok`, `unreachable` or `unusable`) and
  `update_check_answer` (JSON: the newest `version` and its `notes` as GitHub sent
  them, `earlier`, `reaches` and `at`; see below). One
  `user_settings` row for each server admin, `update_check_dismissed`, holds the
  version whose Home card they hid. Three forms write the switch: the version page,
  `/setup` (in the transaction that creates the account) and the feature guide,
  which writes only when the box differs from what the page was drawn with.
  - **An attempt is claimed in the database before the request.** `claim()` reads
    the switch and the time under `BEGIN IMMEDIATE`, and writes the new time. Only
    the caller that wrote it asks: the daily job after a day, **Check now** after a
    minute. Both share the one time, so the next daily check comes a day after a
    press. A crash repeats nothing, and a time in the future counts as due.
    `_save()` takes the same lock and writes only while the stored time is still
    its own, so an answer that arrives after a restored backup is dropped.
  - **A press does not need the switch.** The route passes `pressed=True`, the job
    never does. Without it, `claim()` refuses while the switch is off, and
    `_save()` drops an answer that arrives after a switch-off. With it, neither
    looks at the switch. The switch itself is never written here.
  - **The notices belong to the daily check.** `newest()` (the bell),
    `home_notice()` (the Home card) and `dismiss()` do nothing while the switch is
    off. `newer()` and `state()` (the version page) do not ask, so an answer found
    by a press shows there only. Saving the switch as off deletes the result and
    the answer and keeps the time.
  - **The request** is one GET to `api.github.com` with a fixed User-Agent, for one
    page of the hundred latest releases: no second page, no retry, no redirect,
    2 MB, ten seconds in total. It carries no installed version, so every copy
    sends the same request. `config.update_check_url()` names the address. It has no row in
    `HOST_RATE_LIMITS`, because the claim is the limit.
  - **The versions in between are chosen here, not by GitHub.** `_read_answer()`
    leaves out drafts, prereleases and tags that are no version, and sorts by
    number. A release with unusable notes refuses the whole answer, because leaving
    it out would hide a hole. `_since()` keeps the newest and, as `earlier`, those
    above the running version. `reaches` is the oldest version from which that list
    has no gap: the running one, or the last one listed when the page did not go
    back that far. While the running version is below it, or the row has no
    `reaches`, the page says that there may be more versions and links the
    changelog. Shelf before 0.182.0 wrote and read only `version` and `notes`, so
    either side of an update or a downgrade reads the other's row.
  - **A result belongs to its attempt.** No result, less than 20 seconds after the
    attempt, means that GitHub has not answered yet. While the last attempt did
    not bring the stored version, the page dates that version with `at`.
  - **Fresh and stored answers pass the same validation** (`_checked()`), so a
    hand-edited row shows nothing and breaks no page. `newer()` compares with the
    running version each time it is shown, so an update takes the notice away. The
    link to the release is built from the checked number, never from the answer.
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
  sharing exists and is off. **An expired link takes the same path.**
  `_link()` (`app/routers/share.py`) tests `expires_at` inside its one SQL
  read, against SQLite's clock, the clock that wrote it. No sweep is
  involved, so there is no window in which an expired row still serves.
  Both anonymous routes read the link only through `_link()`, so an expired,
  revoked, unknown or sharing-off token cannot be told apart. Its cover route,
  `/share/{token}/cover/{id}`, is gated the same way and answers every miss
  with those same bytes. The `lend` and `return` scan modes refuse inside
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

**Location labels are outside every feature.** `app/routers/location_page.py`
holds the page of a location (`GET /location/{location_id}`, viewer) and its
label sheet (`GET /location/{location_id}/labels`, editor), and carries no
feature gate. Both read in one explicit transaction, and an unknown, a deleted
and another library's id get the same 404. The page's query code is
`app/services/location_page.py`; its numbers come from `browse_filters` and
`browse_counts`, so they match the Browse links beside them. With `below=1` the
sheet prints `locations.subtree`, each parent before its children.
`app/services/location_labels.py` draws the codes with `segno` (pure Python, no
dependencies of its own) as inline SVG, at error correction level M and 21 mm
wide. A code whose modules would be narrower than 0.33 mm is not drawn, and the
label prints the address as text. Drawing runs in the threadpool. The address
comes from the **Public address** setting (see
[Security posture](#security-posture)); without it nothing is drawn.

Both label sheets share `label_sheet_base.html` (the millimetre geometry, the
toolbar and the print styles) and `app/routers/labels_common.py` (parsing the
layout, sheets, Previous and Next), with the stocks and the 300-label cap from
`copy_labels.py`.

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
admin. The grouping is `app/services/duplicates.py`. The marks for what a merge
will copy come from `item_merge.preview`, which applies the merge's own rules
to each choice of kept record; a group over `MAX_PLANNED` (50) records gets
none. The preview sees only the group, so it still marks an ISBN or barcode
that a live item outside it holds, which the merge leaves out. A merge of several records
is one transaction: a refusal on any target rolls back the targets already
merged, so an `ok: false` answer means nothing was written.

**Digitization** (`digitization`, Everything profile) owns one module,
`app/routers/digitization.py`, whose two routes are editor then feature. The
item page's section and Browse's bulk group are gated inline, and API v1 answers
null for both fields while it is off. The Browse filter is not refused: a
bookmark or saved search that names it still filters and still shows its select,
because dropping it would widen the list. Its counts are not queried while the
feature is off and the filter unused. Migration 135 starts it off where
Valuation is off, like migration 44. The rules for the two values are
under *Frontend*, after disc formats.

**Trip list** (`trip`, Everything profile) owns one module,
`app/routers/trip.py`, whose four routes are editor then feature. The library's
packing list is the table `trip_items`: a row means that the item is on the
list, and `packed` that it is in the bag. It is a fact of the library, so it
names no person and no reason. Only `app/services/trip.py` writes it, and no
column of `items` changes. Reads join `items_live`, so a trashed item is hidden
and comes back with its box; **Clear** alone reads no item and takes those rows
too, so an old trip never returns from Trash. The archive, the CSV export and
API v1 leave the list out. The suggestions are the scope user's: their
`reading_status` through `items_live`, and `series_list.next_volume`, the
Series page's own rule. What can go in the bag is decided in SQL when the
suggestions are read, and again under the write lock when they are added.
The search and the boxes are one GET form: a search carries the ticks in the
address (`item_ids`), and `trip.chosen` draws them first, still ticked. No script
or storage keeps them. An add that left books out leads to `/trip?left_out=<ids>`,
and the page looks up their names itself, without those that are listed by now.
A press names the state it wants (`packed`, `listed`, `removed`, `back`), so a
repeat after a lost reply is harmless, and `packed` never inserts: a book that
somebody else took off stays off. The box is a button with `role="checkbox"`
that draws the stored value, never an `<input>`, which would tick itself. Clear
carries no item id, so its form names the library it was drawn for and
`membership.is_current_member_library` checks it (`GOTCHAS.md` G226). A
migration starts the feature off on every upgrade of an install that has a user.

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

**API tokens** (`api`, Everything profile) owns three modules:
`app/routers/api_v1.py` (`GET /api/v1/stats`, viewer — the versioned JSON
surface, every route declaring a `response_model`, which a test enforces),
`app/routers/api_v1_write.py` (scan, lend and return, editor) and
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

**Gift ideas** (`gifts`, Standard profile) owns `app/routers/gifts.py`, two
routers: the unprefixed page (`GET /gifts`) and the API under `/api/gifts/`
(`POST /api/gifts/{item_id}/claim` and `/release`). It also owns the Sharing
page's toggle, `POST /api/library/members/{user_id}/wishlist` (admin, then
the feature), listed in its `routes`. Every `gifts.py` route declares three
dependencies in this order: `require_role("viewer")`, then `require_gifter`,
then `require_feature("gifts")`. `require_gifter` reads the membership row
and answers a bare `HTTPException(404)` unless the user is a viewer of the
active library with `can_see_wishlist` set. It runs **before** the feature
gate, so an owner, a member or an unflagged viewer gets the same 404 as an
unknown path whether the feature is on or off, never the disabled page. A
user whose account was deleted after Auth resolved it gets the expired-session
answer instead (`UserGone`, below), as the in-lock re-check gives. The
role check still comes first, as the registry lint requires. Claim and
release take `BEGIN IMMEDIATE` as their first statement, then re-check the
user (`live_user.require_live_user`, below) and the flag under the lock. A
refusal a gifter can act on (taken, gone, not yours) answers 200 with the
row and an inline message. The nav tab carries `"flag": "can_see_wishlist"`,
and `visible_tabs` shows it only when the user dict has that key true
(`resolve_memberships` puts the active library's flag there). The feature has
no flag row on an upgraded install, so it reads on (G135). It is inert until
an owner ticks a box, so no migration starts it off.

**Reading journal** (`journal`, Standard profile) owns one module,
`app/routers/journal.py`: the page (`GET /journal`), the item-page timeline
fragment (`GET /api/items/{item_id}/journal`) and the entry routes
(`POST /api/journal/entries`, `…/entries/{entry_id}` and
`…/entries/{entry_id}/delete`), every route viewer then feature. Its nav tab
is in the Explore group, and its client component is the Home strip's
`journalUpdate` dialog. The item page's timeline, the Home strip's
progress line and **Update** button, and the wrap-up's journal line are gated
inline. The wrap-up route adds the periods of journal entries to its **Period**
menu only while the feature is on. Migration 122 starts
it off where Statistics is off (`INSERT OR IGNORE … WHERE EXISTS` a
`feature.stats = '0'` row), so an install that turned the Standard reading
surfaces down gains no tab on upgrade. The data model is under
*Households → Personal state*.

**Shelf Fill** (`shelf_fill`, Standard profile) owns two modules:
`app/routers/shelf_fill.py` (the page, `GET /shelf-fill`, and the scan and pick
routes under `/api/shelf-fill/`) and `app/routers/fill_sessions.py` (start,
list, rename, finish, reopen and delete a session, its panel, put a scan aside
and remove one, under `/api/shelf-fill/sessions`). Every route is editor then
feature. `fill_sessions.router` is registered after `shelf_fill.router`, and
its static `/sessions` paths come before the `{session_id}` ones. A missing
session, or another library's id, answers 404 with an `HX-Trigger` toast; a
refusal the user can correct answers 200 inline. The session bar's Finish,
rename and delete send `X-Fill-Bar` and answer with `HX-Redirect`, so the page
reloads: a finished session stops taking scans at once. The two shared routes
a Shelf Fill card posts to, `POST /api/items/manual` (Save anyway) and
`POST /api/board-games/add`, are core and ungated; they read the session
header themselves. The data model is under *Data*.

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
more households (`POST /api/libraries`), and people join them by invite. A
server admin can also reissue the owner invite of a household with no owner,
and delete an empty one (see *Invites* and *Deleting a library* below).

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
token exists only in the response that made it (`no-store`); `household_invites`
holds its SHA-256, as `api_tokens` does, so a database copy cannot be replayed
as a link. **Consumed means `used_at IS NOT NULL`**; a revoke deletes the row.
A server admin makes a library's first owner invite with the library
(`POST /api/libraries`, one transaction), and can **reissue** it while the
library has no owner (`POST /api/libraries/{id}/owner-invite`). Under one
`BEGIN IMMEDIATE` the route reads the owner count and refuses, writing
nothing, when it is not zero. Otherwise `invites.revoke_role(db, id, "owner")`
deletes every unused owner invite of that library and `invites.create` makes
one new one, in the same transaction, so exactly one owner link is live.
Member and viewer invites are left alone. Revoking first means the 25-invite
cap can refuse a reissue only when 25 member or viewer invites are pending;
that refusal rolls the revoke back, so the old owner link stands. The answer names the library, so the
card can say which library the link is for.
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

**Deleting a library** (`membership.delete_household`, through
`POST /api/libraries/{id}/delete`, server admin). The route encloses
`get_db()` in `household_scope(id)` and opens with `BEGIN IMMEDIATE`; the
function asserts both, and raises `RuntimeError` on a connection scoped to
another library, so a caller that forgot the scope fails instead of sweeping
nothing. The refusals, checked in this order and each raised before any
write: `NoSuchLibrary` (the route answers `404`), `FirstLibrary` (id 1),
`HasMembers` (any `household_members` row, any role, a managed reader's
included, though the Members list and the Libraries card leave readers out) and `HasItems` (any
`items` row, trashed included — a read of the physical table, allowlisted,
because Trash is restorable and `items_live` hides it). The last three answer
`200 {ok: false, message}`. Then the sweep:

- **What is swept is read from the live schema** (`membership.tenant_tables`):
  every table with a `household_id` column and no foreign key from it, less
  `_NOT_SWEPT`. Fifteen tables today. A tenant table added later is swept with
  no edit to the function, for the same reason `insert_item` validates against
  the live `items` table. Each `DELETE` carries the scope predicate. The table
  name is computed, so `make check-deleted` cannot see these statements; the
  tests in `tests/test_library_delete.py` are their guard.
- **`items` is not swept.** `HasItems` has already proved the library holds
  no item row, and the hard delete of an item row stays in the three
  functions `tests/test_item_write.py` names. With no item, the item children
  (`item_copies`, `user_item_state`) are empty too.
- **Foreign keys are deferred for the transaction**
  (`PRAGMA defer_foreign_keys = ON`, which resets at commit). The set delete
  of `locations` can remove a parent before its child, and
  `locations.parent_id … ON DELETE RESTRICT` is checked once, at commit,
  against the whole sweep. Keys stay on. Should that check fail, the
  transaction rolls back and nothing is written.
- **Then the `households` row.** `household_members`, `household_invites`,
  `api_tokens` and `reader_guardians` go with it by `ON DELETE CASCADE`
  (`reader_guardians.household_id` has a foreign key, so `tenant_tables`
  does not sweep it).

**The invariant: library 1 is never deleted.** Every tenant column's
`DEFAULT 1` names it, and so does Audiobookshelf's default target, the
lowest household id (`audiobookshelf.library_targets`). Deleting it would
silently move every unmapped ABS library's next sync into another library.
An ABS library mapped to a deleted library reads as stale (`household_id`
`null`) and does not sync; its Settings row shows the target picker even on a
one-library server, so it can be re-pointed.

**An accepted race.** A background pass that read the household ids before
the delete committed, or an Audiobookshelf sync already between listing its
targets and writing, can still write a row for the gone id (a
`valuation_history` row, or items). No household reads that id, so the rows
are invisible. `households.id` is `AUTOINCREMENT`, so the id is never
reused and they stay invisible; the ABS items are still in Audiobookshelf.
Guarding it would put a lock and a per-item existence check in the sync's
hot loop, which is more risk than the race.

**The invariant: every tenant read goes through a scoped `*_live` view; an
unscoped connection reads nothing.**

- **The scope is per connection.** `get_db()` creates a TEMP table `_scope`
  on every connection and copies the `current_household`, `current_user` and
  `current_actor` contextvars into its one row, `(household_id, user_id,
  sees_private, actor_id)` (`app/household.py`), once, when the connection
  opens. The third value is derived, not copied (see *Item visibility*
  below). `user_id` is the **scope user**, whose reading state the connection
  reads and writes: the signed-in user, or a managed reader they guard, set
  only in `AuthMiddleware`. `actor_id` is the signed-in person while they read
  as a reader and NULL otherwise; `ACTOR_SQL` and `actor(conn)` fall back to
  `user_id` (see [*Managed readers and Reading as*](#managed-readers-and-reading-as)). The user rides only
  with a household; `set_scope` leaves the user and the actor NULL and writes `sees_private = 1`. Every scoped view
  filters on `household_id = (SELECT household_id FROM temp._scope)`, so a
  connection opened with no household sees an empty library. That is why
  `household_scope(hid)` must *enclose* the `get_db()` it means to scope: a
  scope entered after a connection opened does not reach it. The one named
  exception is the boot connection, which sets each row's household in turn
  with `household.set_scope` while it merges legacy `kids_book` rows.
- **Where the scope comes from.** A cookie request: Auth sets the active
  library (`household_id` rides in the user dict, resolved from the user's
  memberships on every request; the `shelf_library` cookie only picks among
  them), and the scope user: the signed-in user, or the reader the
  `shelf_reading_as` cookie names when a guardian row in that library
  confirms it, with the signed-in user as the actor. A bearer request: the library the token was made in. A share link: the token
  is resolved on a connection of its own, then the page's reads run inside
  the link's household and `public_scope()`, with no user. A bearer request
  carries the token's owner as its user, and for a read `current_public`. A background pass: it reads every household id,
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
  existing predicates (untrashed, and for a copy, still here). Every other tenant table but two has a view that
  filters on household only, never on `deleted_at`: `locations_live`,
  `tags_live`, `borrowers_live`, `series_meta_live`, `share_links_live`,
  `release_watches_live`, `audit_sessions_live`, `fill_sessions_live`,
  `fill_entries_live`, `valuation_history_live`, `reader_guardians_live`, `series_tags_live`,
  `item_contents_live`,
  `scan_log_live`, `periodical_publications_live`, `borrow_requests_live`,
  `checkouts_live` (a
  loan belongs to its item's household, trashed item or not), `borrowings_live` (the
  same rule), and
  `authors_live` (global rows, visible where one of this household's items
  uses them). `items_live`, `copies_live`, `checkouts_live`, `borrowings_live` and `authors_live`
  also take the item visibility predicate (see *Item visibility* below).
  Three exceptions have a predicate of their own. `wishlist_claims_live` adds to the
  household filter that the actor (`ACTOR_SQL`: the signed-in person, even
  while they read as a reader) is a viewer of that household with
  `can_see_wishlist = 1`. Owners and members read it empty. It is built in
  `get_db()` beside `copies_live`, not from `_DIRECT_TENANT_TABLES`: each stock
  view is `CREATE TEMP VIEW IF NOT EXISTS`, so a stock view made first would
  win. See *The claim-secrecy invariant* below. `saved_searches_live` adds that
  the row's `user_id` is the actor, and is built there for the same
  reason: the stock view would show every member's searches to the whole
  library. `finished_by_live` is the one view that shows another person's
  status, and only as pairs of item and person: the person named has
  `share_finished = 1` in this library and their status for the item is `read`,
  the actor is an owner or member of the library, and `sees_private = 1`, which
  keeps `public_scope()` (share pages, API tokens) out. It follows the status and
  not `user_reads`, so a Read set back to something else takes the name away,
  though the finished read stays in the person's history. Its one reader is
  `membership.finished_by`, called by the item page alone;
  `tests/test_finished_by_privacy.py` pins both and walks every page.
  Three views are personal as well as scoped, and inherit their household
  through the item: `user_reads_live` holds the scope user's own reads of
  untrashed items this connection may see, `reading_entries_live` joins
  it, so a journal entry shows exactly when its read does, and
  `user_up_next_live` holds the scope user's Up Next queue under the same
  predicates as `user_reads_live` (see *Personal state* below). A fourth
  personal view, `saved_searches_live`, names its household itself, because a
  saved search has no item; it is the actor's, not the scope user's, so a
  guardian reading as a reader keeps their own searches. With no user in
  scope all four are empty.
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
  there is reported without naming the holder; Komga, Kavita and RomM ids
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
  `reader_guardians` is an ordinary direct table with the stock view
  `reader_guardians_live` (it is in `_DIRECT_TENANT_TABLES`), and
  `app/services/guardians.py` reads it only through that view, so a reader
  of another library answers as an id that does not exist.
  `tests/test_household_isolation.py` walks every registered route as a
  second household and fails on a route it cannot classify.
- **The sanctioned exceptions: cross-library reads.** A request reads
  one household, the active one, with two exceptions: this module, and a
  reader's Audiobookshelf import, which has its own loop (below).
  `app/services/cross_library.py` reads the requester's other memberships. Two loops share one body (`_read`):
  `find(user, fn)` reads every library of the user's *except* the active one,
  and `each_library(user, fn)` reads *every* one, the active library
  included, under the same rules. Both take the libraries from
  `user["households"]`, the list Auth resolved for this request; no query
  string, form field or cookie names a library. They open **one connection
  per library**, in id order, inside `household_scope(hid)`, `user_scope(uid)`
  and `public_scope()`, which enclose the `get_db()`. So each read goes
  through that library's `*_live` views with `sees_private = 0` whatever the
  requester's role there — in `each_library`, in the active library too, so
  an owner reading their own library through it does not see its private
  items — and a private or trashed item never crosses. The search and Store
  Mode callers select a fixed minimal field set from **owned rows only**: title, authors
  and media type (`search`), the bare fact of a match (`owners`), or the
  ISBN match codes of every coded row (`owned_codes`), plus the library's
  name. No item id, cover, location or loan state leaves the
  connection. Nothing is written, logged per library or cached on the
  server (Store Mode's browser keeps its codes; see the PWA section). A request
  that already carries `current_public` (a read with a bearer token, or a share link)
  reads nothing: both loops return `[]`. A server admin reads only the
  libraries they are a member of. Four consumers:
  - **Browse's "Search all my libraries"** (`browse_context`, called by
    `/browse` in `routers/pages.py` and `/api/search` in `routers/items.py`).
    Its `all_libraries=1` parameter is a scope, not a filter: it is the one
    name in `browse_filters.RIDERS`, which `filter_includes()` appends to
    every control's `hx-include` and which never enters `FILTERS`,
    `build_where` or the counts. Only `q` crosses, through the `q` filter's
    own condition, on page 1, capped at `GROUP_CAP` (5) rows per library
    with a count of the rest. `/api/v1/items` stays single-library and
    refuses `all_libraries` with `422`.
  - **The scan card's "Also in" line** (`owners`, through
    `items_common._also_in`), on every duplicate guard, the fresh add arm and
    the `not_owned` card, called after the route's own `get_db()` block has
    closed. It is best-effort: a `sqlite3.Error` is swallowed with one
    warning and the card renders without the line.
  - **Store Mode's offline dataset** (`owned_codes`, called by
    `GET /api/store/data` in `routers/store.py` after its own `get_db()`
    block has closed). Each other library's owned rows with an ISBN or a UPC
    are reduced to the sorted union of their `isbn.match_codes` and
    `upc.match_codes` — the same expansion the dataset uses for its own items
    — and returned as
    `elsewhere: [{"name", "codes"}]`, one entry per library that has any.
    No title, author or item id. It is best-effort per library like
    `owners`: a `sqlite3.Error` in one library's read drops that library,
    one at connection open drops them all, and one warning is logged after
    every scoped connection has closed. The dataset itself never fails
    for it.
  - **The Borrowing page** (`borrow_requests.borrowing`, through
    `each_library`, for `GET /borrowing`). Per library it reads the user's
    own requests and the open loans of borrower rows whose `user_id` is the
    user. The keys that leave each connection are a closed list,
    `BORROWING_REQUEST_KEYS` and `BORROWING_LOAN_KEYS`: title, authors, media
    type, status, reply, dates and a derived `loan_state`, plus the request's
    own id for Cancel. No item id, cover, location, borrower, lender or
    decider name. `loan_state` is `open`, `returned`, or `gone` when the
    approved request's loan row was deleted, so a request whose checkout is
    gone never reads as on loan.

  **Two requests write to another library.** The first is Cancel (`borrow_requests.cancel`, for
  `POST /api/borrow-requests/{id}/cancel`). It finds the library holding the
  user's request through `each_library` — never from a library id in the
  form — then opens its own connection scoped to that library and the user,
  and its guarded `UPDATE` also requires the user to be a member there now
  and the request to be theirs and pending. It opens its own connections, so
  the route holds none (G112). Every other borrow-request write (ask,
  approve, decline) runs on the active library's connection. The second is the
  Audiobookshelf import, next.

  **A reader's Audiobookshelf import reads and writes across libraries**
  (`app/services/abs_finished.py`), because a finish names an Audiobookshelf
  item, not a Shelf library. `match_items` asks the libraries in id order, and
  the first item found takes the finish. It asks only a library that is in
  `user["households"]` and still has a membership row. `open_library` opens one
  connection per library inside `household_scope(hid)` and `user_scope(uid)`.
  The active library is read as every page reads it. **Any other library adds
  `public_scope()`**, so a private item there is never named or written,
  whatever the reader's role. Unlike `cross_library`, it reads items that are
  not owned too. The preview shows the title, the library's name and the
  reader's own dates and status. The import writes only the reader's own
  `user_reads` and `user_item_state` rows, and what follows from a status change
  (Up Next). See *Reads are personal too*, below.

**The claim-secrecy invariant: no one in the owning library reads a gift
claim.** A `wishlist_claims` row says that a gifter claimed a wishlist item.
Only the library's gifters may read it: viewers whose `household_members` row
has `can_see_wishlist = 1`. Owners and members never read it, on any page,
export, share link, API or log.

- **Enforced in the view, not the routes.** `wishlist_claims_live` (above)
  keeps a claim only when the actor — the scope's user, or the signed-in
  guardian while they read as a reader — is a flagged viewer of the claim's
  household. So a read that slipped past every route gate would still show an
  owner or member no claim.
- **It fails closed.** With no user in scope — a share page, a background
  loop, a migration — the `EXISTS` finds no membership and the view is empty.
  This is the opposite of the item visibility default, which is open with no
  user.
- **`public_scope()` does not empty it for a flagged viewer.** `open_scope`
  copies `current_user` even under `public_scope()`, and both
  `cross_library.each_library` and a bearer request run that way. A flagged
  viewer in scope is entitled to the claims, so the view still serves them.
  For no user, and for an owner or member, it is empty under `public_scope()`
  too. No public surface reads the view.
- **One reader.** `app/services/gifts.py` is the only code that names
  `wishlist_claims_live`, and every read there serves a gifter's request.
  Its one physical read is `_claim_holder`, the uniqueness prediction for
  `UNIQUE (item_id)` (G107), which answers only "held or not" and never names
  the holder. `tests/test_gift_secrecy.py` pins the census, and walks every
  parameterless `GET`, the item page, the CSV and archive exports,
  `/api/v1/items` and a share page as owner and member before and after a
  claim.
- **Nothing logs a claim.** Claim and release write no `logger` line, because
  `log_entries` is readable at `/logs` by a server admin, usually the owner.
- **What it does not cover:** the raw database. A database backup from
  Settings and a copy of `data/` hold the `wishlist_claims` table, and a
  server admin with the file can read it. The portable archive does not carry
  claims (see *Data*).
- **Claims outlive the flag.** Unticking a viewer, or a role change away from
  viewer (`membership.set_role` clears the flag), hides the page from that
  person and keeps their claims; other gifters still see them. Deleting the
  account deletes them (`claimed_by` is `ON DELETE CASCADE`, never `SET NULL`:
  a claim with no claimer could be released by nobody, G146). Purging the
  item deletes its claim; Trash keeps it. A duplicate merge moves the merged-away item's claim
  to the kept item (`gifts.reparent`, called from
  `item_merge.reparent_children`), and drops it when the kept item already has
  one.

**Personal state: the scope's user.** Five item columns are each user's own,
not the item's: `reading_status`, `date_started`, `date_finished`,
`hardcover_user_book_id` and `rating` (`household.PERSONAL_ITEM_COLUMNS`).
They live in `user_item_state`, one row per `(user_id, item_id)`. That tuple
is the one declaration: the view, the write funnel, the merge fold and the
archive all derive from it, so a sixth personal column needs no hand edit in
any of them. The archive has one exception: it never carries
`hardcover_user_book_id` (see the binding bullet below).
(`scripts/check_items_live.py` keeps a literal copy, which
`tests/test_items_live_lint.py` pins equal to it.)

- **Reads need no change at the call site.** `items_live` is built per
  connection from `PRAGMA table_info(items)` (`_items_live_sql` in
  `app/database.py`), and each personal column is a correlated subquery on
  `user_item_state` for `(SELECT user_id FROM temp._scope)`, under the
  column's own name and in its own place. So every reader of `items_live`
  reads its own user's status. With no user in scope — a share page, a
  background connection outside `user_scope`, a migration — all five read
  NULL. Correlated subqueries rather than a `LEFT JOIN`: a view that is itself
  a join is materialised on the right side of the outer joins that read it
  (tag counts, the scan log); a one-table view flattens everywhere. The view
  is rebuilt on the boot connection after the migrations, so a column a
  migration adds joins it there too.
- **The physical columns are frozen.** They keep their pre-upgrade values,
  nothing reads them through the view, and nothing writes them. `items.rating`
  (migration 103) was never written at all: it exists only so the view can
  place the column, and migration 102 adds its `user_item_state` twin first,
  so the schema never holds a personal `items` column the view cannot
  overlay. The
  write funnel (`item_write.update_item_fields`, `update_items_fields`,
  `insert_item`) peels the personal fields off and upserts them into the
  scope user's `user_item_state` row; a `None` clears that user's column and
  no one else's. A personal write with no user in scope raises
  `household.UserScopeMissing` before the funnel's first write, so a
  background writer of reading state needs `user_scope(uid)` as well as
  `household_scope(hid)`, both enclosing its `get_db()`. `make check-deleted`
  refuses any SQL `UPDATE items` or `INSERT INTO items` that names a personal
  column.
- **Fill-only writes have their own funnel.** Importers and pulls that must
  never overwrite a reader's own value — the Goodreads, StoryGraph and
  LibraryThing CSV import, the scheduled Hardcover sync, and Hardcover's
  Import library on an item that already exists, all for `rating` — call
  `item_write.fill_personal_if_unset(db, item_id, name, value)`. It validates
  like any funnel write, then upserts with `ON CONFLICT ... DO UPDATE ...
  WHERE user_item_state.<name> IS NULL`, so the "only where unset" test is
  part of the write and no read sits between check and change. It needs a
  user in scope, and a trashed or out-of-scope item matches no row. The
  portable archive is not a fill-only importer: its update path overwrites a
  personal column with any non-empty archive value, like every other field —
  except `hardcover_user_book_id`, which it never writes (next bullet).
- **A stored `hardcover_user_book_id` is bound to one Hardcover account, and
  so is a read's `user_reads.hardcover_read_id`.** Each is an id in one
  account's library, and it is used only under the account
  recorded in the reader's `user_settings.hardcover_account_id` (that
  account's `me.id`). `hardcover.bind_account(token, user_id)` checks this
  before every per-account use of a stored id: the single push, the export
  stream, the import stream, the scheduled sync and the reading-state push
  (`hardcover.push_reading_state`). With no binding yet it stores the token's
  account and keeps the ids. With the same account it writes nothing. With a
  different account it clears every one of the reader's user-book ids in
  every household (`item_write.clear_hardcover_user_book_ids`, deliberately
  unscoped by household and including trashed items) and, in the same call,
  every one of their read ids (`reading.clear_hardcover_read_ids`), and
  stores the new account, in one transaction. `me` unreadable → `None`, and the caller
  refuses the run. A run binds once, at its start, so every place a run
  stores an id first asks `hardcover.ids_still_bound(db, user_id, hc_id)`
  under its own write lock. A push that gets no drops only the id. A pull
  stops, because what it fetched describes another account's library: the
  scheduled sync writes nothing more for that reader, so `hc_last_sync` does
  not move and the next poll tries again, and the import ends its stream with
  one `error` event and keeps the books it already wrote. The export takes
  its item snapshot and that check on one connection and refuses the run on a mismatch. **Adopt before create:**
  `push_item_to_hardcover` with no stored id looks the book up in the
  account's library first — the export's `book_id → user_book_id` map from
  one `get_user_books`, then `hardcover.find_user_book` on a miss — and
  updates the entry it finds. It creates one only when Hardcover answers that
  the book is absent; a failed look-up refuses that item, so nothing is added
  twice. `get_user_books` answers `None` for a library it could not read,
  never `[]`, and the import, the export and the scheduled sync stop on it.
  The scheduled sync matches items on the account-free `hardcover_book_id`,
  but binds at its start, so the read ids it stores are the bound account's.
  The portable archive exports the user-book id as null and its import
  ignores it, old archives included (`archive_plan._NOT_IMPORTED`): the
  archive cannot say which account the id belongs to. It never carries a
  read id at all: the export selects `user_reads` columns by name and the
  import inserts named ones, and neither names `hardcover_read_id` or
  `abs_finish_id`. A create stores none,
  an update keeps the recipient's own, and the link is recovered on the
  recipient's next push or export.
- **Rating is half-stars, 1-10.** `app/services/rating.py` holds the scale:
  `validate` (the funnel's check: an `int` or a one- or two-digit string in
  range, never a `bool` or a float; blank clears), `from_stars` (an
  importer's 0-5 star decimal to half-stars, rounding half up, `None` for
  unrated or malformed, never raising) and `stars_text` (`7` → `3½`). The
  item page's control posts to `POST /api/items/{id}/rating`
  (`routers/items_rating.py`, viewer and up), which refuses an item the
  caller cannot see through `items_live` with a 404 before writing.
- **The Hardcover push sends Shelf's current state.**
  `hardcover.push_reading_state(item_id, *, rating_changed=False)` is the
  one fire-and-forget push, started by the status toggle and, through
  `items_common.schedule_hardcover_push` (a linked book-family item only),
  by the star control, Quick Rate and the edit form when a status, a date
  or the rating changed. Feature gate → token → `bind_account` → the
  per-entry `_status_lock` → read the item's *current* row → one
  `update_user_book` carrying `status_id` and `rating`. The rating is
  `rating.to_stars` of Shelf's when it holds one; `rating: null` goes only
  with `rating_changed=True` (the star control, or the edit form's rating
  changing), so a book never rated in Shelf keeps its Hardcover rating
  (`_rating_to_send`). On success, a `read` item with a full-day
  `date_finished` goes on to `_push_finish`, still inside the lock: the
  summary's read already linked → `update_user_book_read` on that id;
  otherwise the entry's latest read (`get_latest_user_book_read`) is
  updated, adopted when it already ends that day, or a new one is inserted
  when there is none or another read of the reader holds it; the id is then
  linked to the summary's read (`reading.link_hardcover_read`) under
  `BEGIN IMMEDIATE` while `ids_still_bound` holds. At most four requests.
  A month- or year-precise date is never sent (`hardcover.is_full_day`), and
  neither is a shared finish: when the summary's read has `shared = 1`,
  `_push_finish` answers `FINISH_NOTHING` with no request, so status and rating
  go out and the date does not.
  The single **Push to Hardcover** holds the entry's lock from its item
  read through the create or update and `_push_finish` (which takes no lock
  of its own: an `asyncio.Lock` is not re-entrant), so a star change made
  meanwhile is sent last; a refused finish (`FINISH_REFUSED`) is answered as
  a partial success with the entry still linked. The export stream sends
  status and rating through `push_item_to_hardcover` and never reconciles
  dates. **Only books go out.** Every way out checks `BOOK_MEDIA_TYPES` on
  the row it is about to send: the export's snapshot, the single push,
  `push_reading_state` and `_push_finish`. The check is not in
  `push_item_to_hardcover`, because a caller's dict may carry no type, and a
  missing one would have to mean "allowed". The stored Hardcover ids stay, so
  an item changed back to a book is linked as before. Bulk edit and the read
  routes push nothing. Coming in is
  fill-only (`fill_personal_if_unset` for the rating,
  `reading.merge_remote_reads` for reads, below), so a value set in both
  places converges on Shelf's at the next push.
- **Reads are personal too, and the summary is a projection of them.**
  `user_reads` holds one row per time a user read an item: `started_at`,
  `ended_at`, and `outcome` — NULL while the read is open, else `finished`
  or `dnf`. `idx_user_reads_open` (partial unique) allows one open read per
  user and item. **The invariant:** a user's `user_item_state` summary is a
  projection of one of their reads, *the summary's read*. `reading` /
  `paused` mean that read is open, `date_started` is its start and
  `date_finished` is NULL. `read` means a closed `finished` read whose dates
  are the summary's. `dnf` means a closed `dnf` read with the summary's
  start; its `ended_at` is the day the reader stopped and is never mirrored
  into `date_finished`, which means *finished*. `want_to_read` or no status
  means no open read. By default the summary's read is the latest read, but
  a backdated close or a corrected summary (migration 119, a legacy archive)
  may describe an older one: the summary the user wrote wins, and is never
  re-projected from the reads. What must never happen is a summary edit
  rewriting a read the summary did not describe. "Latest" has one order
  key, `reading.LATEST_ORDER`: an open read first, then closed reads by the
  day of `ended_at`, or of `created_at` when no end date is known, then by
  id. Reads store `created_at` in local time, the clock the stamped days use.
  **`app/services/reading.py` is the only writer of `user_reads`** (a test
  pins it; the one other writer is migration 119, below). It is reached
  from the funnel, not from call sites: when a write names a reading status
  or date (`reading.READ_COLUMNS`), `item_write._write_personal` first
  snapshots each matched item's summary for the user, runs its upsert, then
  calls `reading.reconcile` with the snapshot. The upsert alone cannot say
  whether the status *changed*, and `reconcile` is keyed on that. A status
  that changes opens, closes or deletes a read (an open read with journal
  entries is closed as `dnf` instead of deleted, below). A write that leaves the
  status as it was creates no read; its dates move the read the summary
  described before the edit (`reading._summary_read`), or the latest read
  when no read projected it, and a date edit that lands on another read's
  exact dates moves none. So every
  status writer — the toggle, the edit form, bulk edit, the CSV importers,
  the Hardcover sync and import, the default scan status — records a read
  with no code of its own. The first of two writer paths beside the funnel's hook is
  `reading.merge_remote_reads`, for a Hardcover entry that carries reads:
  `hardcover.apply_remote_reads` (both pulls, under `BEGIN IMMEDIATE`; each
  has already checked `ids_still_bound` and stopped on a no) merges the remote
  reads first — a read
  already holding the remote id only has missing dates filled, and an open
  one closes when its remote read has finished; else an unlinked read is
  adopted (by end date at the remote's precision, days before months before
  years, then an undated finished read, then the open read); else a read is
  inserted — and then writes `reading.remote_projection` as the summary
  inside `reading.writing_back()`, so the status hook finds nothing left to
  do. A remote id held by a read of another item is left there and skipped,
  except in Import library, for the item it matched or added:
  `reading.release_hardcover_read_ids` first clears that link on the user's
  reads of other live items in the household, because an earlier import had
  put two volumes or two books of a series in one item. The old read keeps
  its dates. The scheduled sync leaves such a link alone.
  Fill, never overwrite: no present date is replaced. A Hardcover finish
  of precision 2 or 3 is stored as `YYYY-MM` or `YYYY`, which `finishes.py`
  reads by prefix (`names_month`, `names_year`), so it counts in its month
  or year and asserts no day; the read editor keeps such a stored value
  unchanged on save and otherwise demands a full day. The second writer path
  beside the hook is `reading.record_finish`, for an Audiobookshelf finish and
  for one recorded for several people (the next two bullets). When a `reading` / `paused` summary is left
  carrying a `date_finished`, `reconcile` returns a correction and the
  funnel clears that date with one `UPDATE`. A rating-only write takes no snapshot.
  `fill_personal_if_unset` refuses a `READ_COLUMNS` name, so it cannot
  bypass the hook. Only the status toggle and Quick Rate stamp today's date,
  through one function, `reading.stamped_dates`: the same status again
  stamps nothing (Read twice, a Quick Rate rescan), and a new read starts
  today. The toggle's `dnf` stamps the read's `ended_at` with
  `reading.stamp_end` in the same transaction. The item page's history
  (`reading.history`, through `user_reads_live`, the scope user's reads of
  an untrashed item) is rendered by `pages.item_detail`, the toggle and the
  read routes, with `finish_together.panel`; a renderer that does not pass both
  shows no history or no panel.
  Its add, edit and delete controls are `routers/items_reads.py`
  (`POST /api/items/{id}/reads`, `…/reads/{read_id}`,
  `…/reads/{read_id}/delete`, viewer and up): each writes the read through
  `reading`, then writes the summary back through `update_item_fields` when
  the latest read changed — and only from a projecting status, so a cleared
  or `want_to_read` summary keeps its reads as history
  (`reading.projected_summary`).
  A merge folds `user_item_state` per user
  and **per column** (`item_merge._reparent_state`): for a user holding a row
  on both items, every personal column the kept row has NULL takes the other
  row's value, and the kept row wins a conflict, so nothing non-NULL on
  either row is lost unless both rows hold a different value for the same
  column. A user with a row on the other item only has it moved. The merge
  then moves every read to the kept item, each keeping its user
  (`reading.reparent`); where a user has an open read on both, the kept
  item's stays and takes the other's journal entries first
  (`journal.move_entries`). `reading.fit_to_summary` then makes each user's reads fit
  the folded summary, which it never changes: the summary wins. When a
  closed read already has the summary's dates, it rewrites no read, so a
  merge of two histories keeps both reads' dates. The archive import ends
  with the same call. The merge also moves each user's Up Next row
  (`up_next.reparent`, after the status fold; below), and the library's
  packing-list row (`trip.reparent`: listed if either item was, packed if
  either was).
- **An Audiobookshelf finish is imported beside the Hardcover reads, by the
  reader and after a preview.** `routers/account_abs.py` has two routes, the
  preview and the import (viewer, then the `abs_sync` feature).
  `audiobookshelf.finished_listens` makes one `GET /api/me` with the reader's
  own key, and no connection is open while it waits. A finish's identity is
  `<progress id>:<finishedAt ms>`, stored in `user_reads.abs_finish_id` and
  unique per user. Both halves are needed: Audiobookshelf keeps one progress
  row per item and overwrites its finish, so a second listen has the same id.
  `abs_finished.classify` is pure and picks the first rule that fits: the
  identity is held; a finished read ended within one day; a read that may be
  the same; an open read that had started by then; anything else. The first two
  write nothing, the fourth closes the open read, and the others add a read.
  **The form only selects.** The import reads Audiobookshelf again, takes every
  date from that reply, and stops if it is another account's.
  **Each finish is one transaction on its own connection**, opened in the
  item's library and the reader's scope, with `BEGIN IMMEDIATE` first. Under
  that lock it checks again that the reader exists, that the stored `abs_token`
  ciphertext and `abs_url` are the ones the run began with (compared, never
  decrypted there), that the reader is still a member, and that the item is
  live and still the match. A private item also needs a role above viewer as
  read there, because the view fixed what it admits when the connection opened.
  Then it classifies again. An identity already held
  is counted as skipped; a different item, read or rule writes nothing and is
  counted as changed. A changed key or address ends
  the run and keeps what was written. One finish that fails does not stop the
  next. `abs_finished.apply_finish` writes the read through
  `reading.record_finish` and the summary inside `reading.writing_back()`. The
  summary moves only when the latest read changed, and here `want_to_read` or
  no status also becomes `read`. Nothing is pushed to Hardcover.
  **`abs_finish_id` is not cleared when the reader connects another account**,
  unlike `hardcover_read_id`. It holds Audiobookshelf's own progress id and is
  only compared with the finishes a reply names, never sent anywhere, so one
  from another account matches nothing.
- **One finish can be recorded for several people.**
  `POST /api/items/{id}/finish` (`routers/items_reads.py`, viewer and up) takes
  the ticked user ids, one date, together or on their own, and a key.
  `app/services/finish_together.py` decides who may be named: the actor and the
  readers they guard, for a book-family item. It checks everyone before the
  first write, and one id that is not theirs refuses the whole submission.
  **Each person is one transaction on their own connection**, readers first and
  the actor last. The funnel and every `*_live` view work for the connection's
  scope user, and a scope is fixed when the connection opens, so one
  transaction cannot write for two people. A reader's connection opens under
  `acting_scope(reader, actor)`, so a private item the actor may see is recorded
  for the reader too. Under each `BEGIN IMMEDIATE` it checks again that the actor
  exists, still guards the reader and can see the item, and that the key is not
  held.
  **The key repairs a run that stopped halfway.** The server mints one each time
  it draws the form and stores it in `user_reads.session_key`, unique per user.
  A refusal the person can correct keeps the key, so sending the form again
  skips whoever has it and fills in the rest. A success draws a new key, so
  recording the book again is a second read.
  The finish closes the person's open read if that had started by the day given
  (`reading.open_read_by`), else it adds a closed read. The summary follows by
  `reading.summary_after_finish`, as for an Audiobookshelf finish. `shared` is 1
  when together was chosen and at least two people were named. The route pushes
  nothing to Hardcover.
- **Finished means a finished read, spelled once.** `app/services/finishes.py`
  holds the one predicate, over `user_reads_live` joined to `items_live`:
  `outcome = 'finished'` with an `ended_at`, and, for a shared read, a reader
  who counts shared reads. Stats, the wrap-up
  (`app/services/wrapups.py`) and the reading goal all count through it, so
  they cannot disagree. `tests/test_finishes.py` fails when another file in
  `app/` spells `outcome = 'finished'` or `reading_status = 'read'`; only
  `database.py` is exempt, for migration 119. The module also answers the
  wrap-up's closer look for a period: finishes of an item finished before
  (`again`), the best-rated finishes (`rated`), and the longest and shortest
  book (`page_extremes`). `stopped` and `stopped_periods` are the two
  functions that are not about a finish: they read `dnf` reads with an
  `ended_at`.
  The summary is not the source, because it describes one read: counted from
  it, **Read again** would take a finish out of this year and a finished
  re-read would take one out of an earlier year. **Counts are reads; covers
  and authors are items.** Two finishes of one book are two in every number,
  but the wrap-up's tiles show the item once, at its latest finish in the
  period, and its top author needs two different items. A finished read stays
  counted when the status later moves to `want_to_read`, `dnf` or none; only
  deleting the read removes it.
- **A shared read counts only for a reader who counts shared reads.** The choice
  is the `user_settings` row `count_shared_reads`, `1` or `0`, one per person and
  not per library. With no row, a managed reader counts them and anyone else does
  not. `app/services/shared_reads.py` spells the rule once, and
  `finishes._FINISHED` holds it, so every count changes together;
  `finishes.again` applies it to the earlier read as well. The rule casts the
  value to an integer, because the setting is text and `users.managed` is not,
  and without the cast a stored `'1'` never equals 1. The item page's history
  ignores the rule and lists every read.
  `POST /api/stats/count-shared-reads` (viewer, then the `stats` feature) writes
  the choice for the scope user, and refuses a card drawn for another library.
  It answers with a page reload, because the goal, the year's bar and the
  **Finished in** tile all change. The box shows only when the reader has a shared
  read in the active library.
- **The yearly reading goal is a `user_settings` row**, key
  `reading_goal.<household id>.<year>`, value the number.
  `app/services/reading_goals.py` is the only code that builds the key or
  parses the value, and a value that does not parse reads as no goal. The key
  names the library because the count does: `user_reads_live` covers the
  active library only, so one goal across libraries would show a different
  progress in each. Household ids are `AUTOINCREMENT`, so a new library never
  picks up a deleted one's goals. The count is `finishes.books_in_year`
  (`BOOK_MEDIA_TYPES`), the same number as the year's bar in **Books Read per
  Year**. `POST /api/stats/reading-goal` (`app/routers/reading_goals.py`,
  viewer, then the `stats` feature) is the one route that writes it. Its form
  carries the library and the year the card was drawn for, and a mismatch on
  either writes nothing: every tab shares one active library, and a tab can
  stay open over New Year. The reader's membership is read again under the
  same lock, and a reader who was removed gets the same answer as a mismatch. Home's row and the wrap-up of a year read the same
  `reading_goals.card`.
- **Up Next is one ordered queue per user and library.** `user_up_next` holds
  one row per queued item: `user_id`, `item_id` (the key, both `ON DELETE
  CASCADE`), `position` and `created_at`. It has no household column: the
  item names the library, and `user_up_next_live` gives the active one's
  queue. **`app/services/up_next.py` is the only writer**
  (`tests/test_item_write.py` pins it). Its `add`, `remove` and `move` run
  under the caller's `BEGIN IMMEDIATE` and re-check the user
  (`live_user.require_live_user`). **The invariant: an item you are reading
  is never in your queue.** `add` refuses an item whose status is `reading`.
  A status that *changes* to `reading`, `read` or `dnf` deletes the row:
  `item_write._write_personal` passes the snapshot it took for `reconcile` to
  `up_next.drop_started`, so every status writer does it with no code of its
  own. The same status saved again drops nothing, so a queued re-read
  survives a date correction. `want_to_read`, `paused` and no status drop
  nothing, and adding never writes a status. A merge folds statuses outside
  that funnel, so `up_next.reparent` runs after the fold: a user with both
  items queued keeps one row at the earlier position, and the row goes when
  the folded status is `reading`. A folded `read` or `dnf` keeps it.
  **`position` is unique per user**, across all their libraries and with the
  rows the view hides included. No index enforces that; the module does. A
  new row takes the highest position plus one, **To top** takes the lowest
  minus one, and a move swaps two. Both ends are read from the physical table
  (G107), and nothing is ever renumbered, so a trashed or private item keeps
  its place and returns to it. The queue holds `up_next.CAP` (20) visible
  items per library, checked at `add` only: a restored item may take it over.
  The routes are `app/routers/up_next.py`, every one viewer, with no feature
  key and no nav tab. A move posts one item, a direction and, for up and
  down, the place the reader saw it at, never the whole order, so a stale tab
  cannot overwrite a newer one. If the item has moved since, nothing is
  written. Home reads the first
  eight through `up_next.listing`, and its want-to-read strip leaves those
  out. API v1, the CSV export and the portable archive do not carry the
  queue; a database backup does.
- **Journal entries belong to a read.** `reading_entries` holds one row per
  dated update: `read_id` (`ON DELETE CASCADE`), `entered_on` (the reader's
  date, which may be backdated), an optional `progress` with its
  `progress_unit` (`page`, `minute` or `percent`), `kind` (`note` or
  `quote`), an optional `body` and `quote_ref`, and `created_at`. It has no
  user, item or household column: the read names all three. **The privacy
  invariant:** an entry is reachable only through a read in the scope
  user's own view (a guardian reaches a managed reader's only while reading
  as it). Every read goes through `reading_entries_live`, which joins
  `user_reads_live`, so another member, a share page, an API token and a
  background connection with no user read nothing. API v1 has no journal
  route. The two allowlisted physical reads are keyed on read ids a caller
  already holds: `journal.has_entries` (the read rules below, which run in a
  merge with another member in scope or none) and
  `journal.entries_for_reads` (the archive export, which carries Trash).
  **`app/services/journal.py` is the only writer of `reading_entries`**
  (`tests/test_item_write.py` pins it). Its interactive writers re-check the
  user (`live_user.require_live_user`) and validate through one function,
  `journal.validate`: a body over 5,000 characters or a quote reference over
  200 is refused, never cut; a new entry's unit must be one the item offers
  (`page` with a page count, `minute` with a duration, `percent` always),
  and an edit may keep the unit the entry already has; progress never
  changes the status. Percent is derived for display and never stored. The
  read an entry attaches to is `reading.entry_read`, resolved at submit
  time: the open read, else the summary's read, else the latest read; with
  no read the entry is refused. The routes are `app/routers/journal.py`.
  **No machine path deletes an open read that has entries.** Every place
  `reading` would delete an open read without the reader asking for it — a
  status written to `want_to_read` or cleared (`reconcile`), and
  `fit_to_summary`'s folds after a merge or an archive import — goes
  through `reading._drop_open_read`, which closes a read with entries as
  `dnf` and keeps it. It stamps no `ended_at`, because the funnel invents no
  date. Only the reader's own delete-read route removes entries, by
  cascade, and its confirmation names the count.
- **What stays the library's:** everything else on an item — tags, the
  wishlist (`list_items`), copies, loans, series. A status change still stamps
  `items.updated_at`, so one member's toggle moves the item in every member's
  "recently updated" order.

### Item visibility

**A `private` item is read only by its library's owners and members** (row
14d). `items.visibility` (migration 89) holds `household`, the default, or
`private`; `public` is reserved and no writer accepts it. The rule lives in
the scope, not in the routes: the third `_scope` value, `sees_private`, is
decided once when the connection opens (`household._sees_private`), in this
order:

| context | `sees_private` |
|---|---|
| `current_public` is set: a share page or a cross-library read (`public_scope()`), or a `GET` or `HEAD` with a bearer token | 0 |
| no user in scope: a background loop, a migration, the boot connection, a CLI tool | 1 |
| a user whose membership in the scoped household is `owner` or `member` | 1 |
| a user who is a viewer there, or not a member | 0 |
| a user in scope and no `household_members` table to ask | 0 |

A `POST` with a bearer token is not in the first row: its owner is a member, so it
reads 1, and `services/private_guard.py` does the rest (see
[*The `/api/v1` surface*](#the-apiv1-surface)).

Whether a user is in scope asks the scope user; the role lookup asks the
actor when one is set (`_scope.actor_id`, see
[*Managed readers and Reading as*](#managed-readers-and-reading-as)). So an
owner reading as a reader, who is a viewer, keeps every private item, and a
viewer guardian reading as one gains none.

- **Read at open, never cached.** The role lookup is one primary-key read
  per connection, so a role change applies on the next connection and no
  session needs a re-check. Only the missing-table error is caught. Nothing
  in it logs, because the log handler writes through `get_db()` and so
  through this function.
- **One predicate, one definition.** `household.visible_sql(alias)` returns
  `(alias.visibility <> 'private' OR (SELECT sees_private FROM temp._scope) =
  1)`. Both `items_live` bodies, `copies_live`, `checkouts_live`, `borrowings_live` and
  `authors_live` call it, so every reader of those views inherits the rule
  with no edit: Browse, search, the item page, Series, Stats, Store Mode's
  sync, `/api/v1`, the share page and CSV export. A viewer's
  `/item/{id}` for a private item gets the `307` to `/browse` that a trashed
  or unknown id gets. Nobody writes the predicate by hand.
- **The open default is deliberate.** Background work must see every row, or
  a sync would re-create an item it cannot see. Every request path that
  serves a person sets a user or `public_scope()`. The instance sync routes
  run as a server admin, who may be a viewer of the target library, so their
  work runs inside `household.user_scope(None)` and reads as the library:
  the per-household loop in `audiobookshelf.sync`, the Audiobookshelf cleanup
  in `routers/sync.py`, `kavita_sync.sync`, and `run_sync` in `routers/komga.py` and
  `routers/romm.py`. None of them writes personal state.
- **Physical reads.** `/covers/{name}` (`routers/cover_files.py`) and the
  Komga and RomM `records_for_item` subselects and `kavita_records.places` take `visible_sql` too. Every
  allowlisted physical read in `scripts/check_items_live.py` states its
  decision in a `[visibility: …]` tag (see *Reading items and copies*).
- **Stored library facts stay the library's.** `check_series`
  (`routers/series.py`) stores Hardcover's `hc_total`, `hc_missing` and
  `hc_books` only from a connection with `sees_private = 1`. A viewer's check
  answers from their own view of the series and stores nothing. The stored
  `hc_books` list carries no labels: the series page (`series_detail_page`)
  labels it on each render against the viewer's own scoped `items_live`, so a
  private volume the viewer cannot see reads as missing for them.
- **Writes.** The update funnel accepts `visibility` (`item_write.VISIBILITIES`)
  and refuses anything else; `insert_item` refuses the field, so every new
  item is `household`. The edit form sends `original_visibility`, the value
  its select rendered with. The route drops an unchanged `household`, so a
  stale form cannot undo a later private, and always writes `private`, so a
  stale private form re-hides an item revealed since: the rule only
  tightens. `POST
  /api/items/bulk-visibility` (JSON `{item_ids, visibility}`) is
  `require_role("editor")`, members included, unlike the owner-only
  `bulk-update`; it resolves the ids through `items_live` under `BEGIN
  IMMEDIATE` and writes only those. It sits above `update_item` in
  `items.py`, because `POST /items/{item_id}` would match its path. A merge
  makes the kept row `private` when any merged-away row is
  (`item_merge.merge_fill`).
- **The portable archive carries visibility; the CSV export does not.**
  Each archived item carries a `visibility` key (format 3), outside
  `_ITEM_COLUMNS` because `insert_item` refuses the field. An import
  applies it only to tighten: a created item marked `private` is set through
  `update_item_fields`, and the record's own `updated_at` is then written
  back over the funnel's stamp; an update adds `private` and never writes
  `household` (the `merge_fill` rule); a restored Trash twin keeps its own
  value; an absent key (a version 1 or 2 archive) means `household` on a
  create and nothing on an update. **An import never widens a private item.** The CSV header
  has no visibility column, so a CSV import takes the default. A database
  backup keeps it.
- **What it does not hide**, accepted at design: container names (tags,
  locations, series watches and Upcoming rows, periodical publication
  titles), the stored `valuation_history` totals on Stats, Store Mode's
  offline copy on a device until its next refresh, and notifications. The
  reminder and alert loops read as the library, so a digest can name a
  private item. Its personal recipients are only owners and members (a
  lender, or every owner and member for the two library digests); the
  server-wide URL gets it only when a server admin is an owner or member of
  the library, and who reads that shared destination is up to it — a second
  server admin outside the library may (see *Background tasks*).

## Data

SQLite in WAL mode at `data/shelf.db`, accessed with the stdlib `sqlite3`
module — hand-written SQL, no ORM. `app/database.py` holds the full
`SCHEMA` for fresh databases and an append-only, versioned `MIGRATIONS`
tuple for upgrades, tracked in `schema_version`. Migrations are idempotent
so an interrupted upgrade replays safely. An entry is one SQL statement or
one Python step. A step (the per-household key rebuilds, the reading-log
retirement) runs in one
transaction with `foreign_keys` off and `legacy_alter_table` on, because a
table rename re-checks every view, the per-connection TEMP ones included;
the step must not add a foreign-key violation. The boot runs `ANALYZE`
after any migration, or when no statistics exist yet, so the planner keeps
choosing ordered indexes; a boot with nothing to migrate writes nothing.

**A database from a newer release is refused before any statement of ours
writes to it.** `refuse_newer_schema(conn)` in `app/database.py` raises
`NewerDatabaseError` when the highest version in `schema_version` is above the
highest in `MIGRATIONS`. The limit is read from `MIGRATIONS` at call time, so
there is no second constant to keep in step. A database with no
`schema_version` table, or an empty one, passes: it is new, or older than
version tracking. Two callers share the function, so they cannot disagree:

- **Startup.** `init_db()` calls it first, when the database file exists, and
  the exception ends the start. The connection is an ordinary one, on purpose.
  `mode=ro` cannot recover the rollback journal a crash leaves, so it would
  stop a healthy database; `get_db()` sets WAL, which is a write. An ordinary
  connection does let SQLite finish its own recovery after a crash.
- **Restore.** `app/services/db_restore.py` calls it on the uploaded temp
  file, among the schema checks and before the migrations, which do not check.

**A restore does everything that can fail before it changes the library.**
`restore_backup` in `app/routers/settings.py` reads the upload and decrypts
it; `db_restore.restore` does the rest, in this order:

1. Write the upload to a private temp file.
2. Check its schema: no triggers, views, virtual tables or attached
   databases, the required tables and columns, and not a newer release's.
3. Run `PRAGMA integrity_check`. Not `quick_check`, which does not compare an
   index with its table.
4. Migrate it with `prepare_database(path)`, the code `init_db()` runs at a
   start, with no household and no user in scope, as at a start.
5. Lift every `token_version` in it above the live maximum. If the live
   database is too damaged to read, the current Unix time stands in. Set
   `household_members.share_finished` to 0 in every library, so that an older
   backup cannot undo a person's opting out.
6. Save the live database as `shelf_before_restore_<YYYYMMDD_HHMMSS>.db` in
   `DATA_DIR`, mode 0600. It is written under a temp name and renamed when
   complete.
7. Copy the temp file over the live database. If this fails, delete the
   earlier saved copies that the one from step 6 makes redundant (below).
8. Clear the nav, feature, currency and Trash-count caches, delete old saved
   copies, and log what the migrations did. Earlier, those rows would go into the replaced database.

**The invariant: nothing writes the library in the live database before the
backup has passed every check and the old one is saved.** Only log rows are
written earlier. A failure up to and including step 7 raises `RestoreRefused`,
whose text is the message on the card.

- **Both copies use SQLite's `backup()`.** A file copy over `shelf.db` would
  leave the old `-wal` beside it, to be replayed over the new file. `backup()`
  is one transaction on the destination, so a failure keeps the old content.
  Step 6 does not use `VACUUM INTO`, which stops on a damaged database, and a
  damaged library is one reason to restore.
- **Each copy has a deadline.** `backup()` retries a locked database for ever,
  and the restore runs on the event loop, so a lock held across an `await`
  would hang the server. A `progress` callback raises after
  `COPY_BUSY_SECONDS` (10) of waiting. The connections use `timeout=0`,
  because SQLite otherwise waits that timeout out before each callback.
- **Three saved copies stay** (`KEEP_SAVED`): the one just made, whatever its
  name says, because local time goes back an hour once a year, and the newest
  two others. This rule runs only after a restore succeeded. Only a regular
  file whose whole name fits the pattern is ever deleted, by this rule or the
  next.
- **A failed step 7 deletes only redundant copies.** The copy from step 6 stays
  and the log names it. An earlier copy goes when the new one passes
  `PRAGMA integrity_check` and holds everything the earlier one holds:
  `sqlite_master` is equal, every table has the same rows, value by value and
  type by type, and `log_entries` may only have gained rows (every older row is
  still there). `sqlite_sequence` is equal but for the `log_entries` row.
  Without this, each retry on a full disk leaves another full-size file.
  - The rows are compared in Python. SQL `EXCEPT` and `=` follow the column's
    collation (`users.username` is `NOCASE`, so `dan` and `Dan` would match),
    and `EXCEPT` ignores repeated rows. Python's `1 == 1.0` is why the type is
    compared too.
  - Both files are opened `mode=ro&immutable=1`, so that no `-wal` or `-shm`
    appears beside them on a disk that may be full. `immutable` ignores a WAL,
    so a `-wal`, `-shm` or `-journal` file beside either copy keeps the earlier
    one.
  - Doubt keeps the copy: a damaged new copy deletes nothing, and an earlier
    copy that cannot be read or compared stays. An error in the clean-up is
    logged and does not change the refusal.

`app/main.py` attaches `SQLiteHandler`, which writes the `app` logger's records
to `log_entries`, **below** its app imports. `app.config` can log a warning
while it is imported, and an earlier handler would write that row before the
check. Such a warning reaches the container log only, not `/logs`.

Main tables: `items` (everything — books, discs, games; ~38 columns incl.
`media_type`, `owned`, `reading_status`, `series_name`/`position`/`label`,
`location_id`, value columns, language, external ids), `item_copies`,
`locations`, `borrowers` (`user_id`, the Shelf account the borrower stands
for, `ON DELETE SET NULL`; see *Borrow requests* below) + `checkouts`
(`lent_by`, the user who made the
loan, `ON DELETE SET NULL`; NULL means "lender unknown" and nothing else —
every loan made before the column existed, and every loan an archive
imports), `borrow_requests` (below), `tags` (`name` unique NOCASE within a household, plus a
nullable `media_type` **scope**) + `item_tags`, `series_tags` (the tags of a
series, keyed `(household_id, series_name, tag_id)`: a series has no id, so the
key is its trimmed name, NOCASE) and `item_tags_removed` (the tags a person took
off an item, keyed `(item_id, tag_id)`, a child of `items` with no view) — see
*Tags* below — `authors` + `item_authors`
(the author index, below), `series_meta` (Hardcover
completeness: the counts `hc_total`/`hc_missing` and `hc_books`, the raw book
list Hardcover returned, as JSON with no status labels. Labels are computed
on render against the viewer's own scope, through
`app/services/series_completeness.py` — one classifier serves the check route
and the series page, so they cannot disagree, and it is given book rows only.
Every reader parses `hc_books` through `series_completeness.parse_stored_books`,
and a list of the wrong shape reads as never checked. A series is identified by
`app/services/series_names.py` — spaces trimmed at either end, ASCII `A–Z`
folded, nothing else — and every series route, the card grouping, the
orphaned-meta GC and Release radar compare names through it. `hc_books` is a cache and is
deliberately not archived; a failed lookup never overwrites it, and a check
whose series was removed during the Hardcover call stores nothing), `user_reads` (one row per
read: `user_id`, `item_id`, `started_at`, `ended_at`, `outcome` NULL while open
or `finished`/`dnf`, `created_at`, and `hardcover_read_id`, the Hardcover read
it is linked to, `abs_finish_id`, the Audiobookshelf finish it was imported
from, and `session_key`, the **Record a finish** submission that made or closed
it, each unique per user where set (`idx_user_reads_session` for the last); and
`shared`, 1 when the book was read together, else 0; both foreign keys `ON DELETE CASCADE`, at
most one open read per user and item; it replaced `reading_log` in migration 119 — see
*Households → Personal state*), `reading_entries` (the reading journal: one
row per dated update on a read, `read_id` `ON DELETE CASCADE`, no user or
item column of its own; read through `reading_entries_live` — see
*Households → Personal state*), `user_up_next` (one user's ordered Up Next
queue: `position` and `created_at`, keyed `(user_id, item_id)`, both `ON DELETE
CASCADE`; read through `user_up_next_live` — see *Households → Personal
state*), `saved_searches` (one user's named Browse queries in one library: a
direct tenant table with `household_id`, `user_id` `ON DELETE CASCADE`, `name`,
`query` and `created_at`, `UNIQUE (user_id, household_id, name)` with names
compared without case; read only through `saved_searches_live` — see
*Frontend*), `trip_items` (one library's packing list: `item_id` the primary
key, `ON DELETE CASCADE`, `household_id` and `packed`; read through
`trip_items_live` — see **Trip list** under the features), `item_contents` (the
articles of an issue: `item_id` `ON DELETE CASCADE`, `household_id`, `position`,
`title`, `authors`, `pages` and the folded `search_text`; read through
`item_contents_live` — see **Periodicals** under the features), `user_item_state` (one user's `reading_status`, `date_started`,
`date_finished`, `hardcover_user_book_id` and `rating` for one item, keyed
`(user_id, item_id)`, both `ON DELETE CASCADE`; the same five columns on
`items` are frozen pre-upgrade copies, `rating` always NULL there — see *Households → Personal state*),
`user_settings` (per-user key/value: the personal `hardcover_token`,
`notify_url` and `abs_token`, encrypted with the same key and functions as the
sensitive `settings` rows, plus `abs_token_url`, the server address `abs_token`
was saved for, stored plain, `notify_format`, `hc_last_sync`,
`loan_reminder_last_sent`, `start_page` (the name of the page the installed app
opens on), `theme` (`light` or `dark`; no row follows the device),
`hardcover_account_id`, the Hardcover account
the reader's stored user-book ids belong to, `count_shared_reads` (whether
shared reads count, written only through `app/services/shared_reads.py`), and
`reading_goal.<household id>.<year>`, the yearly reading goal, written only
through `app/services/reading_goals.py` and keyed by library because its count
is — see *Households → Personal state*, `bell_seen.<household id>`, JSON with
the highest request, loan, price and announcement id the bell has listed to
this person in that library and the time of the last opening, and
`bell_seen_version`, the newest version it has listed, `bell_seen_update`, the
version whose update it listed last, and `update_notes_seen`, the version that ran
when this person last opened the version page after an update, all written only by
`app/services/notices.py`, which reads a damaged row as nothing seen;
`app/services/user_settings.py`), `users` (with
`is_server_admin`, the instance flag, `managed`, set on a managed reader that
can never sign in, and `role`, a legacy mirror; see *Households* and
*Request path → Managed readers and Reading as*), `reader_guardians` (who may
read as a managed reader: a direct tenant table keyed
`(reader_id, guardian_id)`, both `users(id)` `ON DELETE CASCADE`, with
`household_id` `ON DELETE CASCADE` to `households`, so the rows leave with
their library, and `created_at`; indexed on `guardian_id`; read only through
`reader_guardians_live`; not in the portable archive), `households` +
`household_members` + `household_invites` (libraries, who is in each in which
role — plus `household_members.can_see_wishlist`, the gift-ideas flag, read
as true only with `role = 'viewer'`, and `household_members.share_finished`,
the person's own choice to show what they have finished, written only by
`membership.set_share_finished` for the signed-in person and set to 0 by a restore — and single-use invite links stored as a SHA-256 hash with `role`,
`label`, `expires_at`, `used_at`, and `created_by`/`used_by`
`ON DELETE SET NULL`), `settings` (k/v, secrets encrypted),
`share_links` (a public link's token, scope and library, plus an optional
`expires_at`, past which `_link()` refuses it, and `created_by`
`ON DELETE SET NULL`, where `NULL` means unknown or deleted; an expired row
stays until revoked), `scan_log`, `game_platforms`, `valuation_history`,
`price_history` (append-only list-price observations for wishlisted books,
one row per lookup, a `NULL` price recording a miss),
`cover_queue`, `lists` (named lists — one seeded row, `wishlist`) +
`list_items` (which items are on which list),
`legacy_book_mappings` (a confirmed legacy price-point
barcode -> ISBN-13 choice, constrained in the schema to a 17-digit barcode
and a 978/979 ISBN), `item_links`, and the per-family side tables described
below — `music_releases` + `music_media` + `music_tracks` +
`music_identifiers`, `periodical_publications` + `periodical_issues`,
`romm_records`, `komga_records` and `kavita_records`, `audit_sessions` + `audit_entries`
(shelf audits, below), `fill_sessions` + `fill_entries` (Shelf Fill
sessions, below), `release_watches` + `upcoming_releases` (the release
radar, under *Background tasks*), `api_tokens` and `user_identities`
(both below), and `duplicate_dismissals` (one row per pair of records
the user called *not duplicates*, stored `(min id, max id)` under a `CHECK`;
both ids `ON DELETE CASCADE`, so a purge removes the rows and a trash keeps
them), and `wishlist_claims` (one gifter's claim on one wishlist item: a
direct tenant table with `household_id`, `item_id` and `claimed_by`, both
`ON DELETE CASCADE`, and `UNIQUE (item_id)`, so an item has at most one
claim; read only through `wishlist_claims_live` — see *Households → The
claim-secrecy invariant*).

**What the library borrowed** (`borrowings`, #368) is a table of its own, not a kind of
checkout: a checkout says that our item is away, this says that somebody else's is here.
`app/services/borrowings.py` is its only writer. The household comes from the item, and at
most one row of an item is open (`returned_on IS NULL`, a partial unique index).
"Borrowed" is never a fourth ownership state: the item is simply not owned, so every rule
that reads `owned = 1` (valuation, statistics, Store Mode, share pages) leaves it out with
no rule of its own. What needs a rule is a write that *makes* it owned:

- **A person says so** (edit form, bulk edit, CSV with an `owned` cell, a returned copy):
  the update funnel in `item_write` ends the open loan (`end_bought`) in the same
  transaction, when `owned` goes from 0 to 1.
- **The app concludes it** from a scan (`promote_wishlisted`, a restore from Trash through
  an add, Shelf Fill): it asks for an open loan first, leaves the item not owned and says so on
  the card (`GOTCHAS.md` G339). This holds with Lending off too.

**Returned** also clears the location of an item that is not owned, through
`update_item_fields`, so the audit stops expecting it. Its copies lose theirs, also one that went
to Trash or left during the loan (`gone_copies`), which a restore would bring back. Such a
copy also refuses a merge with an owned record (`item_merge.hides_borrowed_copy`). The edit
form decides by what it was drawn with (`borrowing_id`, `newest_borrowing_id`, `original_owned`, `original_location_id`, `original_lender`, `original_borrowed_due`):
a stale form neither opens, ends nor buys a loan that somebody changed since.
The browser's Back fills a fresh form with the old values, and then an old location would
look like a new choice. So when a save ended the loan, `redrawSavedForm` (`static/js/item_edit.js`)
keeps the browser from restoring the location. When the loan ended elsewhere (Returned on the
item's page), a `pageshow` listener there takes back a restored tick, with its name, date and
location. A page that is older than the end of its loan (another tab, the browser's memory)
is saved without the loan, and the next page says so (`item_edit_answer.LOAN_ENDED`).

Browse's bulk edit (`POST /api/borrowings/bulk`, editor and up, rules in
`services/borrowings_bulk.py`) never turns an owned item into a borrowed one without the
explicit `not_owned`, never changes the lender of an open loan, and starts a loan only for
a name. It answers with what it left alone and why. A trashed item keeps its loan, which no
list and no reminder reads; only the Trash page shows it (`open_in_trash`). The archive
carries `borrowings` without `recorded_by` and `soon_sent_for`, and an import writes them
for created items only (`archive_borrowed.py`).

**Borrow requests: approval is the loan.** A `borrow_requests` row is one
viewer's ask for one item: a direct tenant table whose `household_id` is the
item's library, with `item_id` and `requester_id` (both `ON DELETE CASCADE`,
so deleting the account deletes its requests), `status` (`pending`,
`approved`, `declined`, `cancelled`), a `note` and a `reply` (each cut to 500
characters after `strip()`), `decided_by` and `decided_at`, and `checkout_id`
(`ON DELETE SET NULL`). The state is `status` and nothing else (G146):
`decided_by` NULL on a decided row means the decider's account was deleted
(a cancel stamps the requester), and `checkout_id` NULL on an approved row
means the loan row was deleted. A partial unique index allows one pending
request per `(item_id, requester_id)`, so a second ask is a no-op. The four
writes a person makes live in `app/services/borrow_requests.py`, each closing its own
`BEGIN IMMEDIATE` transaction (commit or rollback) before it returns (G18,
G3), and each answering a code that the route maps to a redirect (G58).
**Approve** is the lend in the same transaction: it re-checks the item (live,
owned, not private, not on loan) and the requester (still a member here, and
not the approver), finds or inserts the requester's borrower row, inserts
the `checkouts` row with `lent_by` the approver, and stamps the request with
its `checkout_id`. **`borrowers.user_id` is set only by that insert.** The
borrower is the lowest-id row already linked to the account, or a new row
named after the account's display name with the first free suffix (`Sam
(2)`) when any borrower here has that name, compared without case. No write
re-points an existing row and nothing matches a borrower to an account by
name, so a plain-named borrower never becomes someone's account; NULL means
no linked account, and nothing else. The library's list, its count and the
item page's count share one predicate, `ACTIONABLE_CONDITION`: pending, and
the item live in `items_live` and not private (an approver's connection sees
private items, so the test is explicit). A merge moves an item's requests to
the kept record, and one requester pending on both collapses to one
(`item_merge._reparent_requests`). **Hiding an item declines its pending
requests, in the hiding transaction** (`borrow_requests.decline_pending_for_items`):
the update funnels when they write `visibility = 'private'`,
`item_write.trash_item` when it moves the row, and `_reparent_requests` for a
kept record that is already private. Its predicate is the negation of
`ACTIONABLE_CONDITION`'s `EXISTS`, so a request is never left pending where no
one can act on it, and restoring or revealing the item reopens nothing.
`decided_by` is the actor (the signed-in person, never a reader they read
as), NULL when there is none (a sync), and `reply`
stays NULL. The Borrowing page keeps such a declined row with no title
(`LEFT JOIN items_live` under `public_scope()`).

**The series number is two columns.** `series_position` (REAL) is the key
every reader computes with: gap finding, the Hardcover position fallback,
series progress. `series_label` (TEXT) holds what the user typed (`3.10`,
`44a`) only when it differs from the number's own rendering. The invariant:
a label is shown only while its leading number still equals
`series_position`, so a provider that overwrites the number never has to
clear the label — the display falls back to the number. Members sort
naturally over the displayed text (3.9 < 3.10). A label can list the volumes of
an omnibus (`8, 15, 19`, `1-3`). `series_number.volumes` is the one reader of
such a list, and the completeness check, the gaps and the next volume count
with it instead of the bare position, so a query for them selects both columns.
`app/services/series_number.py`
owns the rule; templates use its `series_number` filter. Its `sort_text` gives
the same order as a text, which `get_db()` registers as the SQLite function
`series_sort_text` for Browse's series sort; like `book_lang_key`, it may appear
in no schema object.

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
a foreign key to `users` (`ON DELETE CASCADE`), so deleting a user
deletes their tokens; password and role changes do not. **A token reads the
library it was made in:** `household_id` (`ON DELETE CASCADE` to
`households`) is set at mint from the creator's active library
(`api_tokens.create` takes it as a required keyword, with no fallback), and
the upgrade gave each existing token its user's lowest membership.
`resolve` inner-joins `household_members` on the token's library and user, so
a token whose user has left that library, or whose library is `NULL`, resolves
to nothing; it never follows the browser's active library. `resolve` also
joins `users` with `managed = 0`, so a token row naming a managed reader never
resolves. Revoking is a hard
delete. The table is not in the portable archive. Neither are
`household_members`, `household_invites`, `user_identities` nor
`reader_guardians`: like users (managed readers included) and API tokens they
are instance data, and a database backup carries them. A managed reader's
history leaves in an archive exported while reading as it, which carries the
scope user's reading state like any export.
Nor are `borrow_requests` and `borrowers.user_id`: user ids are not portable
between servers, and a request is transient workflow state. Nor is
`wishlist_claims`, by decision: the archive is the owner's, and the owner
never reads claims. The archive format stays 3. The export
selects a borrower's `name` only, and the import resolves an archive
borrower name against rows with `user_id IS NULL` only
(`archive_apply._get_or_create_borrower`; the preview walks the same names
through `archive_borrowers.borrower_names`). A name held only by a linked row
takes the next free suffix, so an imported loan never lands on a linked
borrower and never shows on that account's Borrowing page.

**External identities are a link, not an account.** A `user_identities` row
says that the account `subject` at the sign-in provider `issuer` is this Shelf
user. Both columns hold the provider's validated `iss` and `sub` claims
exactly as received, compared case-sensitively, with no slash or case
normalisation. The row also holds `created_at` and `last_used_at`. It holds no
token, email, name or other claim. `UNIQUE (issuer, subject)` maps one
provider account to one Shelf user. `UNIQUE (user_id, issuer)` gives a user
one link per provider. `user_id` is `ON DELETE CASCADE` to `users`, so
deleting a user deletes their links. `app/services/identities.py` owns the
table. `find_user` is the only lookup the sign-in path may use, and it never
matches by email or username, nor a managed reader's link. `link` never creates a user: a provider account
with no link signs in to nothing. No route calls the service yet. OIDC sign-in
(#89) is what will call it. The table is server-wide, like `users`, so it is
outside the households lint (`make check-deleted`). It is not in the portable
archive.

**Audits: the entries are the record, the report is computed.** An
`audit_sessions` row is one audit — `scope` (`location` or `library`), its
`location_id` (`ON DELETE SET NULL`), a `location_name` snapshot taken at
start, `started_at`/`finished_at`, `notes`. An `audit_entries` row is one scan
recorded into it (`ON DELETE CASCADE` from the session) — `item_id`, `copy_id`
and the scan's `location_id`, each `ON DELETE SET NULL`, plus `raw_code`,
`result` (`confirmed` / `relocated` / `elsewhere` / `not_owned` / `in_trash` /
`copy_left`)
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

**Shelf Fill sessions: the entries are the record of a filing run.** A
`fill_sessions` row is one named run of scans (migration 128): its `name`, the
last shelf (`location_id`, `ON DELETE SET NULL`, with `location_name` as
text), the `media_type`, `platform` and default `tags` the last scan used,
`started_by` (`SET NULL`), `started_at` and `finished_at` (NULL while open).
A `fill_entries` row is one scan recorded into it (migration 129,
`ON DELETE CASCADE` from the session): a `request_key`, the `barcode`, the
shelf with its name, the scan's own type, platform and tags, `result`
(`added` / `moved` / `deferred`), `item_id` and `copy_id` (both `SET NULL`),
`scanned_by`, `scanned_at` and `resolved_at`, under
`UNIQUE (session_id, request_key)`. Both are direct tenant tables read only
through their `_live` views, and both ids are `AUTOINCREMENT`, because the
session id is in the page address (`/shelf-fill?session=N`). As for audits,
**a NULL foreign key never carries domain meaning**: a deleted shelf, item or
user leaves `result` as it was. `app/services/fill_sessions.py` is the only
module that names either table.

- **The open session is in the address, not on the server.** There is no
  "active session" per user: `static/js/shelf-fill.js` sends
  `X-Shelf-Fill-Session` from the page and an `X-Shelf-Fill-Key` per
  submission, made with `crypto.getRandomValues`. A submission that got no
  answer, or a failed one, repeats its key for the same path, code and shelf;
  an answered one clears it. A typed scan's key is chosen when the scan is made
  and stays with it in the scan queue (in memory, not in `sessionStorage`), so two
  quick scans of one barcode have two keys and **Send again** repeats the scan's
  own. A missing or malformed key gets a server-made one, which means no
  dedup for that request. Without the session header every Shelf Fill path is
  the one it was before sessions.
- **A filing and its decision commit together.** The scan, the pressing pick
  and the film pick run their filing inside `fill_sessions.claiming`, a
  `ContextVar` block that holds the session, the key, the shelf and the
  put-aside entry, if any. `insert_item` (a new or a restored row),
  `promote_wishlisted` and `item_add.answer_holder` (a restored row that
  becomes owned) consume it through `claim_pending`, on their caller's
  connection: it records the entry as `added`, or resolves the put-aside one,
  in the transaction that files the item. If another request has used the key
  or decided the entry meanwhile, it raises and the filing rolls back, so two
  answers to one decision file one item. A session finished during the lookup
  still records the item; after a deleted one the item is filed without an
  entry or a position, and the card says so. An ISBN confirmed for an older
  book barcode is saved with the claim too, so a refused answer does not change
  it.
- **The placement is a second transaction, and completes that entry.**
  `_place_recording` (`app/routers/shelf_fill.py`) takes `BEGIN IMMEDIATE`,
  re-reads the session and the key, sets the position and names the placed copy
  on the claimed entry. If it fails, the item stays filed and recorded, without
  a position.
- **A duplicate claims nothing, because it files nothing new.**
  `check_claim` refuses it before it is logged when its key is used or its
  entry is decided. Otherwise `_place_recording` places the item and writes the
  entry, then commits once, so the scan is recorded exactly when it took
  effect; a key or a decision that arrived in between rolls the placement back.
- **A repeated key is answered from its entry.** The route looks the key up
  before any work. The card says *Already recorded in this session*, not
  *shelved*, when the recorded copy has no position on the entry's shelf: its
  placement failed, or the first request is still at it. A finished or deleted
  session refuses a scan at the same point, before anything is filed.
- **The shared routes check and record in their own write lock.** **Save
  anyway** (`POST /api/items/manual`) and the board-game pick (`POST
  /api/board-games/add`) record through
  `fill_sessions.record_for_request`, called twice inside their own write lock:
  once before the duplicate guard, to refuse, and once with the filed item.
  Both file with no shelf position. Each recorded scan also writes its shelf,
  type, platform and tags back to the session, which is how a session resumes.
- **Decide later stores a barcode, not an item.** `POST
  /api/shelf-fill/sessions/{id}/defer` writes a `deferred` entry with the
  card's own scan snapshot. **Look up again** posts that snapshot through the
  ordinary scan route with `fill_entry`, every card that comes back carries
  it, and the filing turns the entry into `added` or `moved` in its own
  transaction (`resolve`, whose `WHERE result = 'deferred'` makes a second
  resolver find it decided). A second answer adds no item and places nothing:
  its card says *Already decided*, also when the entry was removed during the
  lookup. `scanned_by` stays the person who put it aside.
- **A decided entry goes back in its place.** `anchor_for` reads the nearest
  earlier *filed* entry of the same session, shelf and `scanned_by`; only that
  one counts. If its copy is still on the shelf with a position,
  `_insert_copy_after` puts the new copy at the next position and moves every
  copy behind it up one, through the copy write funnel with
  `expect_location_id`, in the same transaction. Otherwise the copy is
  appended and the card says *Placed at the end of the shelf*.
- **The panel is read, never stored.** Counts read the entries; the
  no-position warning reads the recorded copies as they are now
  (`copies_live`, `position_order IS NULL`), so arranging the shelf clears it.
  A filed row names its item only through `items_live`; a trashed one is
  *Item not available*, without its barcode.
- **Deleting a session deletes only the record.** The cascade takes the
  entries; no item, copy or position changes. A merge moves `fill_entries`
  onto the kept record (`fill_sessions.reparent`, from
  `item_merge.reparent_children`). Sessions are in a database backup and not
  in the portable archive.

**Duplicates: groups are computed, dismissals are the record.** A duplicate
group is computed per request from `items_live` — no cache, no stored key —
on one of two keys: an identifier key (`to_isbn13` of `isbn`, else `isbn10`,
else `upc` — the permissive helper, so a pre-#20 UPC filed in `isbn` meets its
correctly filed twin) or, only for rows with no identifier, a title + author
key (`title_match.fold_title` plus the first author's `name_key`). **A group
never crosses `media_type`; the periodical and music families are in neither list;
an empty title fold never groups** (a title with no letter or digit, such as
"???", folds to `""`; titles in every script have a key). A group is
hidden while every pair in it is in `duplicate_dismissals`, read joined through
`items_live` on both sides. **Magazine issues have a third list**
(`duplicates.issue_groups`): `services/periodical_twins.py` finds the pairs, and
`periodical_records.twin_rank` decides them: full barcode, what is precise at an
add (`_same_issue`), the number if nothing contradicts it, or a label with more
than a year. A scan always asks about such a label, so it does not count where the
later issue came from a scan (`items.source`): the person said "another issue".
For a number or date that answer is written into `duplicate_dismissals` when it is given
(`duplicates.keep_apart`). Every two issues of a group match, since a merge makes
one of them all, an issue is in one group only, and a dismissed pair is never in
one group. Only issues that meet under a key of `twin_keys` are compared, so the
time does not grow with the square of a long run. `periodical_twins.taken` works out the
marks and must follow `periodical_records.reparent`. **A merge moves audit
entries onto the kept
record**: `item_merge.reparent_children` re-points `audit_entries` with the
other child tables, so an audit report keeps the merged-away record's rows;
`price_history` and `duplicate_dismissals` are left to the cascade. Dismissals
are not in the portable archive.

**The portable archive is versioned, and an older reader refuses a newer
archive.** The code is split eight ways behind the `services/archive.py`
facade: `archive_format` (the format contract), `archive_reader`,
`archive_export`, `archive_match` (which local row a record is, and what an
update must not write onto it), `archive_pairs` (the records that only a title
can place), `archive_plan` (reads only), `archive_apply` (the item
writes) and `archive_history` (the reads, checkout and valuation-history
merges `apply_plan` runs after its item loop; it never imports
`archive_apply`, and reaches the run's savepoint through the run it is passed).
Outside that chain, `archive_messages` holds the
sentences of the preview's and the import's error list, one function each,
`archive_values` says which values no record can have (a list in the page count,
a number beyond 64 bits, half a Unicode character) with the sentences for them,
and the preview, the pairing and the import ask it about every record first, so
all three refuse the same ones. It also reads the number columns: text that is a
number becomes one, a blank becomes NULL, and "x" refuses the record, except where
an old version stored a provider's text,
`archive_borrowers` says which borrower an imported name lands on (reads only,
for the preview and the import alike), and
`archive_tmp` (imports only `app.config`) creates each
request's temp zip and sweeps stray ones; see **Archive requests are isolated
from each other** below.
The reader takes no database, because it is the trust boundary for an
untrusted file (`tests/test_archive_modules.py` pins that). It refuses an
archive whose library lists hold an entry that is not a JSON object, or a tag,
borrower or series `name` that is not a string, or an entry of its lists of
names with half a Unicode character, before anything is planned.
`services/archive_export.py` writes `FORMAT_VERSION`
(`services/archive_format.py`) into the manifest, and
`services/archive_reader.py` refuses a higher one with its "Upgrade Shelf"
message, so a key that
would change an import's meaning ships with a bump rather than being silently
ignored by an older Shelf. Version 2 added Trash (*Writing items*, below).
Version 3 adds three things: the location tree (`label`, `parent` — the
parent's full `name` — and `sort_order` on each `locations` entry), a
top-level `game_platforms` list of exactly the platforms the exported items
use, and each item's `visibility` (see *Item visibility*). A version 1 or 2
archive still reads: its location entries carry neither `label` nor `parent`
and are roots named by their whole `name`, it names no platforms, and its
items carry no visibility. `game_platforms` is instance-global, so an import
adds a listed platform only for a server admin: the routes pass
`may_create_platforms=bool(user.get("is_server_admin"))` to `merge_archive`,
`plan_archive` (`services/archive_plan.py`) and `apply_plan`
(`services/archive_apply.py`) (default `False`), and apply recomputes the
decision from its own request rather than trusting the staged plan. For anyone
else a `create` or `update` record on a platform the server lacks is refused
before its first write, and the preview names the platform; `skip` and
`restore` verdicts never consult it. An existing slug keeps its local name.
An item's `contents` (the articles of an issue) are a key of its record, checked in
the preflight. A new item gets them, and a matched one only when it has none.
The archive's library keys are a closed list (`_LIBRARY_KEYS`, plus
`game_platforms`), so a table it does not name is not carried: `item_links`,
`duplicate_dismissals`, the audit tables, the music release tables, the
periodical tables, `borrow_requests`, `saved_searches`, `trip_items` and
`item_tags_removed` travel only in a
database backup (`GOTCHAS.md` G147). A saved search could not be copied as it
is: its query names locations and authors by this server's ids.
The manifest's optional `library` key, the exporting library's name, ships
without a bump because it changes no import's meaning. It is
display-only (`archive_reader.library_label`, trimmed and capped at 100
characters), the plan route returns it as `source_library` for the preview,
and an import always lands in the requester's own scope. An export with no
`households` row writes no key (G87).

**Archive requests are isolated from each other, and so are libraries.** The
invariant: no archive request reads a file, or a staged preview, that another
library's request or another person's wrote. Two halves hold it.

- **Each request has its own temp file.** An export builds its zip on disk so
  it can stream every cover, and an import writes the upload to disk because
  `read_archive` takes a path. `archive_tmp.new_tmp_zip` creates each one in
  `DATA_DIR` with `tempfile.mkstemp`: an exclusive create, mode 0600, a random
  name with the prefix `shelf_archive_` or `shelf_import_`. The files once had
  one fixed name each, so two requests in flight (two libraries, or one owner
  in two tabs) wrote the same file and one could stream or read the other's
  library. A name per library would still race inside one library, so the
  name is per request. Every route unlinks its file in a `finally`: the
  export around the response's send, so a 416 for an unsatisfiable range or a
  client gone mid-send removes it too, and it answers `Cache-Control:
  no-store`; the import routes around the read. Only a killed process leaves
  its file. So all four archive routes (export, the
  legacy import, plan and apply) first run `archive_tmp.sweep_stray()`. It
  deletes prefixed `.zip` files at the top level of `DATA_DIR` that are older
  than 6 hours (`STRAY_MAX_AGE_SECONDS`), skips symlinks and subdirectories,
  and ignores an error on one file. The old fixed names match the prefixes,
  so a leftover from before goes too.
- **A staged preview is bound to its library and user.** `import_staging`
  writes `<upload_id>.plan.json` as an envelope, `{"owner": {"household_id",
  "user_id"}, "plan"}`. Both reads, `staged_path` and `load_plan`, take the
  asking pair and return `None` unless it equals the recorded one; a `None`
  on either side never matches. `/apply` answers a mismatch exactly as it
  answers an expired upload ("Preview expired — upload the archive again."),
  so another user cannot learn that a preview exists, and an owner who
  switched library is told to preview again. `stage` evicts only the same
  pair's earlier upload: one preview per person per library, not one per
  server. A file it cannot attribute is left to the 30-minute TTL sweep, and
  a pre-upgrade bare plan reads as expired.

**A database backup leaves no copy behind.** Each download writes its own
private temp file (`backup_tmp.new_tmp`: `mkstemp` in `DATA_DIR`, mode 0600),
so two at once cannot collide. `SelfRemovingFileResponse`
(`app/file_response.py`, shared with the archive export) deletes it when the
reply ends, however it ends, and both replies carry `Cache-Control: no-store`.
An encrypted backup deletes the plain copy as soon as it is read. A restore
writes its upload, and the saved copy in progress, to the same kind of file, and
`backup_tmp.discard` deletes each with the `-wal`, `-shm` and `-journal` files
SQLite may leave beside it. Only a killed
process leaves a file, so `backup_tmp.sweep_stray` runs at startup and before
each backup and restore, under the archive sweep's rules and its 6-hour age. It
takes the side files too, but only beside a temp name: the live `shelf.db-wal`
holds data. It also takes the three fixed names older releases left,
`shelf_backup.db`, `shelf_backup.db.enc` and `shelf_restore_tmp.db`. The temp prefix is `shelf_dbcopy_`, never
`shelf_backup_`: that is the name of the file the user downloads, and a sweep
on it would delete a real backup someone copied into the data directory.

**Each archive record imports whole or not at all.** The plan matches a record
to a live item on ISBN (exactly, then, for an old item, without the white space
stored around it: `Library.holding`, which the CSV import uses too), then on UPC (the key the insert funnel's
collision rule uses, so a UPC twin is a `skip` or `update`, not a failed
insert; both in `archive_match._dedupe_lookup`), then — only for a record with no
valid ISBN (G81) — by title, together with every other record of that title
(`archive_pairs`; see *Same-title items in an import* below). Both stages build
that pairing with one function, `archive_plan._paired`, over the items that were
there before the import. `_classify` puts the parts in order: a live ISBN or
barcode, a live title match, then Trash the same way. A record set aside is a
`skip` with no `basis` and its reason in `aside`. Each plan record carries `twin`,
the id of its partner, and apply treats another partner as drift. A record that
fails its write does not give its item to another record: the others keep the
partners the preview showed. A record is
preflighted first (`archive_plan._record_preflight`, and the platform decision in
`archive_apply._apply_record`), so the preview names every refusal it can
predict before anything is written (`GOTCHAS.md` G190): the refused record is one
of the preview's errors and is in none of its counts. It is then written
inside its own `SAVEPOINT archive_record` (`ImportRun.savepoint`), taken under
the `BEGIN IMMEDIATE` `apply_plan` opens before its registry snapshot (G18).
That savepoint is for what no preview predicts — a value SQLite will not bind,
a UNIQUE collision the pairing missed — so a record that raises after its
first write is rolled back and reported as one error, and the rest of the
archive applies. The run state rolls back with it: `ImportRun.mark()` and
`rewind()` restore the counters and `deselected`, drop the record's warnings
from `errors`, drop the entries it added to the tag, borrower and location
caches (all three live on the run; they are add-only and insertion-ordered, so
the keys past the mark are the record's) and restore `known_platforms`. The
record's `id_map` entry and its cover are written only after `RELEASE`
(`archive_apply._land`): SQLite hands a rolled-back id out again, so a cover
file or history mapping written inside the savepoint would attach to the next
item. `id_map` is keyed by `archive_plan._ref_key`, as pairing is. Each
`checkouts` row takes its own `SAVEPOINT archive_history`, and the
`valuation_history` section takes one for the whole section — half a
chart is worse than none. Reads go per created item: one `SAVEPOINT
archive_history` per item, and inside it one `SAVEPOINT archive_read` per
read, so a bad read is one error and the item's other reads still attach.
A savepoint needs an outer transaction (with none,
`RELEASE` commits — G16), so `apply_plan` takes `BEGIN IMMEDIATE` whenever a
selected section can write, the valuation-only apply included, and takes no
savepoint when nothing can. A failure of the savepoint machinery itself
(`archive_format.ArchiveSavepointError`) is never reported per record: it
aborts the import, and the request rolls everything back.

**Each CSV row imports whole or not at all.** The route
(`routers/items_csv.py`) holds the write transaction for the whole import:
`BEGIN IMMEDIATE`, unless the live-user check has already opened one. Each
row runs `csv_import.import_row` inside `csv_import.row_savepoint`, which
takes `SAVEPOINT csv_row`. A row that raises is rolled back to the savepoint
and reported as one error; its item, a restore from Trash, a move to Trash,
its tags, copies and the locations it created all go with it. The row
does not publish its own effects. `import_row` returns a `RowOutcome` — the
row's count, its in-file dedup key, its cover and Audiobookshelf-link
hand-offs, its `dropped` entries — and the route applies it to the run only
after `RELEASE`. A failed row therefore reserves no in-file key, so a
corrected copy later in the file still imports, and no cover job points at
an id the rollback freed. The per-import location cache
(`csv_import.RowLocations`) is rewound to its mark on a rollback, so the next
row is never handed the id of a location that no longer exists. The cache is
keyed on the stripped name and leaves case folding to the database's
`COLLATE NOCASE`, which folds A–Z only. A failure of the savepoint machinery
itself — no open transaction, or a `SAVEPOINT`, `ROLLBACK TO`, `RELEASE` or
rewind that raises — is a `csv_import.CsvSavepointError`. It is never a row
error: it aborts the import, and nothing is committed. `row_savepoint` is
modelled on the archive's `ImportRun.savepoint` but is a separate helper on
purpose: that one rewinds the archive's run state and raises the archive's
error type, and sharing it would put the archive import at risk for no
change in behaviour.

**Same-title items in an import are paired together, before the first write.**
A row with no ISBN, barcode or ASIN to go by can only be placed by its title, and
two items can share title, author and type. Four modules, each with one job:

- `services/title_pairs.py` is the rule for one title: its rows and its items,
  Trash included, in, and one answer per row out: an item, a new item, or a reason
  to set it aside (`repeat`, `unsure`, `deleted`). Pure. Best agreement goes first,
  so neither file order nor id order decides anything the rows can.
- `services/import_pairs.py` reads the household's items once and runs the rule for
  each title of the file. It then pairs the title **again, in memory, against what
  the rows would leave** (the second-run check). If the next import of the same file
  would answer differently, the whole title is set aside as `unsure`.
- `csv_pairs.py` and `archive_pairs.py` prepare each side's rows, let an identifier
  decide first, and project what the writer would leave. **A change to
  `update_from_row`, `_update_fields` or a restore must be made in the projection
  too**; `tests/test_same_title_random.py` compares the two.

A CSV row that fails gives its item back, one found by its barcode included, and
the title's rows that have not run are paired again (`FilePairs.failed`), so a
corrected repeat still lands. Of the rows that share a new barcode only one makes
an item: a later one counts once every row before it has failed. An archive record that renames the item its barcode
found counts for the new title only when its update would pass every check the
preview knows; otherwise the item stays under its old title. A second record
that an ISBN or a barcode leads to the same item is a `repeat`, and so is a
second record with the ISBN of a book the import is about to add, or with one that an
update is about to write on the item its barcode found. A record that
the create or update checks refuse does not count as that first one, and the update
checks are asked only where several records share the ISBN. A deleted record is out
of date, so it is the `repeat` when the file holds a live record of the same ISBN
and type, wherever each stands. If that live record can neither be added nor write
the ISBN by its barcode, the deleted one may still land in Trash, but it is never written over a live item. Rows are
an item each in an archive, an Audible file and Shelf's own CSV, which is known by
its `source` column; in any other CSV a repeated title is one book
(`csv_pairs.rows_are_items`), and its second row takes an item of its own only when
it agrees with that one better than with the first row's. Both answers carry `set_aside` and `set_aside_count`,
and those rows are counted as skipped.

**CSV rows marked `deleted` run last, and never edit an item.**
`csv_import.rows_deleted_last` holds them back until every other row has run,
because a deleted row read first could claim the in-file key its live
twin needs. Row numbers stay the file's own. Only the generic format has the
column. `import_row` skips a deleted row that matches any item, live or
trashed, in both modes and before any write. The skip also comes before the
row's location is checked, so a match is skipped even when its `Room / Shelf`
does not exist. A deleted row that matches nothing is created, so its location
is still checked. By title it takes only an item in Trash, unless it is the
title's only row and there is only one item. Beside a live twin it is a second
item in Shelf's own CSV, and set aside as `deleted` in any other. The archive does
not reorder, and matches only against items that were there before the import.

**The archive carries `reads`**, the exporting user's reads of every exported
item, Trash included, as `{item_id, started_at, ended_at, outcome,
created_at}`, with no format-version bump: an older reader ignores the key and
imports no history. A shared read also carries `shared: 1`; without the key a
read is not shared, and the import honours it only on a `finished` read.
`session_key` does not travel: it guards one submission on one server. The two provider links, `hardcover_read_id` and
`abs_finish_id`, do not travel: each names a row in one person's account. After
a restore, the one-day rule recognises an imported Audiobookshelf finish. On import a non-empty `reads` wins; otherwise a non-empty
legacy `reading_log` is read as `finished` reads
(`archive_history._archived_reads`) — the reader turns an absent key into
`[]`, so absent and empty are one answer. Reads attach only to an item the
import created (an `id_map` entry); a matched or restored item keeps its own.
`reading.replace_closed_reads` deletes the closed reads the funnel's hook made
from the imported summary, replaces the open one only when the archive carries
one, inserts the archive's rows and ends with `fit_to_summary`, so the item
carries exactly the archive's reads. The selection key, the preview count and
the `deselected` counter are still named `reading_log`; only their visible
words say reads.
**Each `reads` row also carries `entries`**, that read's journal entries,
oldest first, as `{entered_on, progress, progress_unit, kind, body,
quote_ref, created_at}`. The export reads them with one physical query keyed
on the exported read ids (`journal.entries_for_reads`), so Trash's entries
travel too. The reader coerces only top-level keys, so the import validates
each entry in `journal.attach_archived`: the same `journal.validate` as
interactive input, with every unit allowed and no "today", each entry in its
own savepoint nested in its read's, so a bad entry is one error and its read
and siblings keep. A non-list `entries` makes that read row one error.
Deselecting reads drops their entries with them. A reader from before the
journal ignores the nested key.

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

**A migration step can retire a table.** Migration 119
(`_retire_reading_log_step`) moves `reading_log` into `user_reads` and drops
it, in one transaction: each log row with a live user and item becomes a
`finished` read; every `reading` / `paused` summary loses its `date_finished`;
every `reading` / `paused` summary gets an open read from its start, every
`dnf` summary a `dnf` read with no end, and a `read` summary with no copied
read a `finished` read from its dates; and on a `read` summary the latest read
takes the summary's dates, even when that moves it behind an older log row:
the summary is not re-projected, and that read stays the summary's read. It joins the physical `items` and `users`, so Trash
keeps its history and a row whose user is gone (or was never named) is not
carried. A retired table then breaks two things the replay and its tests rely
on. First, older entries still name it — entry 97 is an `ALTER TABLE
reading_log` — and on a fresh install the table never exists. `RETIRED_TABLES`
(`{"reading_log": 119}`) makes `_is_benign_migration_error` forgive `no such
table: reading_log` from an entry *older* than 119 only; a newer entry naming
it, or a typo'd name, is still an error. Second,
`tests/conftest.py::bootstrap_sql_before` rebuilds an older schema for the
migration tests by undoing each later step's `copy_edit` on
`MIGRATION_TABLES`. The table's CREATE moved into `READING_LOG_CREATE`, and
`MIGRATION_TABLES` keeps a unique, non-empty `-- reading_log: retired by
migration 119` line where it stood, so a schema before 119 gets the table
back.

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
  schema, and the restore validator in `app/services/db_restore.py` refuses any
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
silent, and no other `sqlite3.connect` call in the app queries item rows:
`init_db()`'s version check reads only `sqlite_master` and `schema_version`,
and a restore's own connections read the uploaded file's schema, run its
integrity check, read the live session versions and copy whole databases. The
restore migrates the uploaded file through `get_db(path)`, which has the views.

**A second TEMP view, `copies_live`, does the same for `item_copies`** — and it
**joins the items relation**, which is the design decision rather than an
implementation detail:

```sql
CREATE TEMP VIEW IF NOT EXISTS copies_live AS
SELECT c.* FROM item_copies c JOIN items i ON i.id = c.item_id
WHERE c.deleted_at IS NULL AND i.deleted_at IS NULL AND c.left_on IS NULL;
```

(The household and item visibility predicates are left out here; see
*Households*.) A copy is live only if **it** is untrashed, **its item** is
untrashed **and it is still here**: `left_on` is the day a copy left the
household (*A copy that left keeps its row*, below). Two
things follow from the join. Trashing an item needs no write to its copies at all, so a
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
filter, CSV export, the scan card's Move and Inventory modes)
keeps working on `name` alone without learning the hierarchy. The portable
archive is the exception that carries the tree: from format 3 each
`locations` entry has its `label`, its parent's full `name` and its
`sort_order`, and the import rebuilds nodes parents-first through
`locations.create_location`, reusing any node `find_by_path` already finds. The cost is that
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
`item_write.py` mirrors a written `location_id` into that item's primary copy.
With no primary copy, it creates one for an owned item only; an unowned item
keeps the location in the seam alone. An update that turns an unowned, located
item with no live copy owned creates that copy (`_copy_what_became_owned`). A
null never invents a copy, and secondary copies are
never moved by the legacy field. In the other direction, `add_copy` sets the
item's location to its first copy's, and clears it when that copy has none — see `app/services/item_copies.py` and
`docs/item-copies.md`. Two writes skip the seam on purpose, both for a merge.
`item_write.set_location_without_copy` is for a kept item with no live
copy and no location: it takes the merged-away item's location as a field and
creates no copy. `item_write.mark_owned_without_copy` marks the kept item owned
because the merged-away one was, and does not turn the kept item's wished-for
shelf into a copy. The edit form drops a blank location over a blank stored one,
since writing it would clear a primary copy's own shelf. It also drops an
unchanged location on an item with no live copy, since writing it would create
one. The upgrade backfill creates a primary
copy only for an item that is *both* owned and already located; `owned` alone
is not treated as evidence that a row is physical.

**The seam is no longer the whole story in the UI.** Since 0.38.0 (issue #116)
the item page, the audit report (`app/services/audits.py`), Scan's Inventory and
Lookup modes, and the portable archive all read the copies relation rather than
the seam, because a merged item legitimately has copies in two rooms and the
seam names only one. (They read it through `copies_live`, not the physical
table — see the read invariant below — except the archive export, which carries
trashed and departed copies and so reads the physical table.)
Where an item has no copy rows at all — an unowned item with a location has
none — those readers fall back to the seam, which is then
the only answer there is. Browse's Location filter, its counts and its list
view's Location column read every live copy as well as the seam, so an item is
found under each place it sits (still one row per item). Scan's Move mode, the
valuation report and the Stats dashboard still group by the seam, deliberately:
per-copy totals would change the numbers on an insurance report, which is its
own decision.

**`item_copies` has a write funnel.** `insert_copy` and `update_copy` in
`app/services/item_copies.py` are the only way a row reaches or changes in the
table, and `purge_copy` (Trash's Delete permanently, trashed copies only) /
`delete_copies_for_item` (the archive import's placeholder removal) the only
ways one leaves it, exactly as `item_write.py` is for `items`: column names are validated against
`PRAGMA table_info`, so an unknown column raises instead of being dropped, and
a location change clears the copy's location-scoped `position_order` unless the
caller sets one explicitly. Both check a `location_id` they are given
(`write_targets.validated_location_id`): one that is not in this library raises
`UnknownLocationError`, a `ValueError`, and the reply is the same whether
another library has it or nobody does. `tests/test_item_write.py` enforces the funnel by
scanning `app/` for raw statements. Two set-based `INSERT ... SELECT` backfills
stay raw and are allowlisted by path — migration 26's, which runs before any
application code is importable, and `backfill_legacy_locations`. `add_copy`
and `trash_copy` sit above the row-level pair and hold the rules no caller
should reproduce: numbering a new copy above the item's highest, deciding
`is_primary` from what the item already has, and promoting the lowest-numbered
survivor when the primary is removed. See `docs/item-copies.md`.

**A copy that left keeps its row.** `item_copies.left_on`, `left_reason` and
`left_note` (migrations 136–138, MIGRATIONS-only like `missing_since`) record
that a copy was donated, sold, given as a gift, replaced or lost. It is not
Trash: Trash holds records made by mistake and can purge them, while this
history is meant to stay. `copies_live` hides the row, so its readers stop
counting the copy with no per-site predicate. `depart_copy`, `edit_departure`
and `return_copy` (`services/item_copies.py`) are the only writers.
`services/copy_departures.py` holds what a person may record: an item's last
live copy cannot leave while the item is on loan, nor, when the item is owned,
without an answer about ownership. The reasons and the parsers are apart, in
`services/copy_departure_values.py`, because the archive reader judges an
imported departure by them and must not reach a database.
`copy_departures.block_context` drops the note for a viewer, so no template can
show it. The archive carries the three columns without a `FORMAT_VERSION` bump,
so an older Shelf ignores them and imports a departed copy as a live one. See
`docs/item-copies.md`.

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
`MEDIA_TYPES` is the flat list of fourteen; three frozensets name the families
over it — `BOOK_MEDIA_TYPES` (book, audiobook, eBook, comic, manga),
`PERIODICAL_MEDIA_TYPES` (magazine) and `MUSIC_MEDIA_TYPES` (vinyl, cassette,
cd, digital music). `dvd`, `video_game`,
`board_game` and `puzzle` belong to no family, deliberately.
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
  each other. **The release id counts only for a music item.** An item changed to
  another type keeps its release row, but `music._release_holder` no longer
  answers with it, and `music_catalog.save_release` clears the id from such an
  item of the same library, in Trash or not, when it saves it on another. A scan
  with a music type picked also passes over such an item, which still holds the
  barcode (`items_common._find_barcode_row`). Format links are made between music
  items only.
- **Periodicals.** `periodical_publications` is the ongoing thing, with a
  `COLLATE NOCASE` ISSN unique within its household (each household has its
  own publications); `periodical_issues` is 1:1 with `items` and
  points at it. So a run of one magazine is one publication row and many item
  rows, which is the whole reason the family is modelled separately from books.
  The ISSN is the publication's identity: a stored ISSN is never replaced
  by a different one, and a title match only lets an ISSN-less publication
  adopt its first ISSN. So same-titled editions — the US and UK *Wired* —
  stay separate publications.
  An issue is recognised by its full barcode (EAN and add-on), else by volume
  and number, by full date, or by number and year. Anything less matches only the
  same entry made twice, and then buys no wish and gives no barcode. Two full barcodes that differ, or a year, volume or number that both
  give and that differs, make two issues: numbers restart every year, and the
  match may mark a wish as owned (`periodical_records.find_duplicate_issue`).
  An issue has two dates: `issue_date`, a full day, and `cover_date_label`, the
  words on the cover ("Spring 2024"), which also gives the year. The title of a
  themed issue is `items.subtitle`. A merge moves the issue to a kept magazine
  that has none, and otherwise gives it a barcode it lacks and, if the two do not
  contradict each other, the parts it lacks (`periodical_records.reparent`). Two
  publications that are one (`same_publication`) end as the one with the ISSN.
  `periodical_records.set_times` gives the time by which the issues of one
  publication sort, on its page and when a shelf is arranged by issue.
  **The contents of an issue** (#312) are rows of `item_contents`, keyed on the
  item and not on `periodical_issues`: a plain magazine has them too, and another
  type could later. `services/item_contents.py` is the only writer. They are
  offered for `magazine` alone, whether the Periodicals feature is on or off, and
  an item that has some keeps them when its type changes. A form carries the stamp
  of the text it was drawn from; a write with an old one stores nothing and shows
  both. An article that is sent again because no answer came carries the texts sent
  before, so a correction takes the place of the stored one (`add_again`).
  `services/contents_text.py` reads a pasted list, in time that grows with
  the text only, and a person corrects it before anything is stored. `search_text`
  is `word_search.fold` of title and authors, stored because the articles would
  push the items out of `fold`'s cache; a change of `fold` needs a migration that
  folds the rows again. Browse asks about the articles in one uncorrelated
  subquery for each statement, and looks up the names of the matches for the rows
  of one page (`item_contents.matches`).
  The family is named rather than hardcoded to `magazine` so journals and
  newspapers can join it without every consumer being rewritten.

**`item_links` connects two items, and a group is derived rather than stored.**
The table is a pair of `items` ids with a `link_type` — `format`, `related` or
`adaptation` — `UNIQUE(item_a_id, item_b_id)`, cascading from both sides.
`services/media_groups.py` treats a group as the *connected component* reachable
from a row, so linking A–B and B–C presents all three together and unlinking
splits the set without rewriting a group id anywhere.

The item page carries **two** surfaces over that one table, and the split is
deliberate. The **Your editions** block follows `link_type = 'format'` only,
through as many steps as needed, because it asserts the same content in another
format — which `related` and `adaptation` are not. Directly linked adaptations
get their own **Adaptations** list in the same block. `services/editions.py`
builds it for the page and for the link and unlink replies, and
`media_groups.edition_ids` and `related_ids` are two calls of one walk that
checks every edge against `items_live`, so a trashed or invisible item connects
nothing. The access links in each row come from stored values (`abs_id`, and the
Komga, Kavita and RomM holdings); no request leaves the server to build them. The
block is the shared fragment `fragments/also_available_as.html`, which always
renders its `#also-available-as` target (empty when nothing is linked); a
successful link or unlink response carries it as an HTMX out-of-band swap
beside the panel, so the block follows the edit without a reload. The panel's own GETs and refused mutations send no
replacement. The **Related Media panel** (`routers/related_media.py`, drawn with
`item_detail.html` below the tags, in the page's own read snapshot, so that nothing
below it moves after the page has loaded) shows the whole connected
group across all three types, labelling a direct link apart from a member
reached only through a third item. Its four endpoints sit under
`/api/related-media/` — panel (kept for a page that was open before the panel came
with it), catalogue search, link, unlink — and the search
excludes every item already in the component, so a redundant edge cannot be
added merely to make a transitive member direct. Adding and removing need
editor or admin; the panel itself is readable by a viewer. Reads go through
`items_live`, so a trashed item leaves every panel, search and link target.
Only two callers infer a `format` link from an ISBN or a title, and both after
their own transaction has committed, on a fresh connection (the pressings of one
MusicBrainz release group are linked by that id, in `music_catalog.py`):
`audiobookshelf.auto_link(origin_ids)` runs after every Audiobookshelf sync
for the synced rows, and after an Audible CSV import for the audiobooks it
created or matched. The sync runs it once per target household, inside that
household's scope and after that household's libraries are written, so a
`format` link never spans households. It links an origin to a live row of a different media
type that shares its ISBN, or else its normalized title and first author.
The title is compared by `title_match.title_key`, after a leading English
article and the subtitle are dropped, and a title that normalises to nothing
never title-matches. A colon right after a Chinese, Japanese or Korean character
starts a subtitle without a space after it too (`title_match.spaced_colon`).
A fraction is one word of the key, however it is written: "½" and "1/2"
(`app/services/title_fractions.py`). So it is never the number of a volume.
`title_match.same_book` then compares what follows the main title: the numbers
first, and then the words.

For the numbers it asks `same_volume`, which compares those of the
dropped part or, when that has none, of the stored subtitle. When these are equal,
the volumes that both stored subtitles name must be equal too: "Saga: Part One"
with "Volume 1" is not the one with "Volume 2". `key_numbers`
reads them: digits, roman numerals up to xii, a number word up to twelve beside a
volume word ("Book One", "Erster Band"), and in Chinese and Japanese 第一巻 and
marks such as 上 and 下. Its answer is `False` for other numbers or volumes, or when
one title goes on with a volume number in digits or roman numerals. It is `None`
when one side alone has a number, which may be a year, an edition or a volume in words.

The words are those of the dropped part and of the stored subtitle together
(`subtitle_text`), so that neither hides the other. A stored subtitle that only
repeats the main title counts as none (`subtitle_keys`). Numbers, a volume word beside one
and small words ("the", "und") are left out, and so is an edition or a kind of book at
the end ("A Novel", "Deluxe Edition"). A box ("Boxed Set") is not one of its books, so
its words stay. Equal words keep the answer of the numbers. If one side has all the
words of the other and more, the answer is `None`, and if each has a word the other
lacks, it is `False`: two books. So a subtitle in another wording or language makes two
books of one, which costs an item or a link and never loses a book.

On `False` the two are not linked. Otherwise they are linked only when no other item
with that title and a compatible author, the origin included, is a second book that the
one that says less could be (`title_match.no_other_fits`). For the numbers that is
`not_among_volumes`: on `None` those items name one volume at most, by title and by
stored subtitle, and when both have the same numbers and one side alone stores a volume,
this holds among the items with the same numbers. For the words, no item may have all
words of the shorter side and one that the longer side lacks, unless it has all the
words of the longer side too. When the origin is the one that says more (`says_more`),
the same must hold for the authors that fit the other item: one with no author fits two
books whose authors are spelled differently.

Import library asks the same functions (`routers/hardcover._of_the_same_volume`). Items
that answer `True` stand alone, and `no_other_fits` is asked for them too. Without one,
it takes an item on `None` only when no other item with that title and author, or one
this run added, fits as well, that item has no Hardcover id, and a book that names a
number or words brings one. Items with the book's own numbers come before the others
there: "One Piece: Volume One" is not placed on a bare "One Piece" beside "One Piece:
Volume One: Romance Dawn".
`auto_link` keeps each title's keys for the length of one
call, because it compares every origin with every item.

**An Audible import also tells `auto_link` the subtitles in its file.** Skip mode does
not store the subtitle of an audiobook it matched, so the stored fields alone could link
the audio of volume 2 to the print of volume 1. The import hands over the file's subtitle
for each existing audiobook it matched, by ASIN or by title (`RowOutcome.file_subtitle`).
It counts for that call only, and only where the stored subtitle is empty, both when the
audiobook is the origin and when it is another item of the title. A sync has no file and
sees the stored fields only.

The Related Media panel never infers one: a `related` or `adaptation` link
exists because someone made it.

**Import library matches a title under the write lock, and by its author.** The
title index (`_TitleIndex`) is read before the first book and says only which
ids to look at. `_title_candidates` takes in the items added since, then reads
the candidates again under the lock that covers the write, and compares title
and surname again. So an item that was renamed or trashed during the run is not
written to, and one that a person added is found. Left out of the items added
since are those linked to a Hardcover book, and of all candidates those that are not
of the book family (`BOOK_MEDIA_TYPES`) at that moment. An item the run itself made is never a
match by title, so two records of one title stay two items on a first import. It
only shows the volume rule which volumes exist. Among the candidates,
`authors.matches` compares the book's first author with the item's first author.
If any agrees, only those stay; if none does, the ones linked to a Hardcover
book drop out, since they are another person's book. An unlinked item comes
before a linked one. Then the volume rule above decides.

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
description when a token is present. A Google Books answer can list several
volumes: the first that names the ISBN, in any written form, is used, else the first
that names no ISBN at all. A volume of another ISBN is never used, so the answer can be
"not found".

**A book's language and the search language are separate lists.**
`national.BOOK_LANGS` is every language an item can be recorded in, the two
Chinese scripts (`zh-Hant`, `zh-Hans`) included; `national.SEARCH_LANGS` is
the shorter, ordered list behind the preferred search language, and only it
reaches provider search. Providers never set a script: `to_iso639_1` keeps
only a code's primary subtag, so a looked-up Chinese book is stored as plain
`zh`.

**One function groups a language's spellings, for the menu and the filter.**
`national.book_lang_key` turns every stored spelling (`gle`, `GA`, a code
with a tab or no-break space around it) into one key. `get_db()` registers it
on each connection as the SQLite function `book_lang_key`. The Browse
language filter calls it in SQL (`book_lang_key(i.language) = ?`), and the
menu groups the distinct stored values with the same Python function, so the
two cannot disagree. A code Shelf cannot name is its own key and matches
exactly. The function exists only on connections `get_db()` opens, so it
never appears in a persistent schema object: no view, index or trigger may
call it.

**Every author a provider reports is kept, through one funnel.** Open
Library, Hardcover and Google Books build `items.authors` with
`authors.join_names`: the provider's own order, blanks and exact repeats
dropped, comma-joined, `NULL` when nothing is left. Near-identical spellings
are deliberately *not* collapsed — `authors.matches()` treats "J. Smith" and
"John Smith" as one person, which is right for validating a lookup and wrong
for counting contributors. The funnel refuses a bare string (iterating one
would store its characters) and a bare mapping (iterating one would store
its keys), so each client drops a wrong shape before calling. Open Library,
Google Books and Hardcover's edition and library answers read the list through
`provider_fields`: a string or a mapping in its place is dropped, and the book
is kept without authors. `hardcover.search_books` wraps a string instead, since
that search index sends one author that way. In all of them a lone surrogate is
dropped from a name. BN (`bn.py`) uses the same funnel after MARC author-relator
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
**A DNB series never comes from a paperback line.** `_parse_record` reads MARC 800,
the series entry under an author's name, and 245 $n, a volume number in the title
itself ("Black butler", "26"). It does not read 490 and 830 of a printed book,
which mostly say "rororo 24305". The e-book of the same book has no such line, so its
490 names the story's series. When neither the record nor Hardcover names a series,
`_lookup_metadata` therefore calls `dnb.ebook_series`: one more paced request, by
title and author, for online editions only. An edition counts when title, author and
publishing house agree, and editions that name different volumes give no series. A
number of four or more digits is no volume, and a name that fits any author
("Ausgewählte Werke") is no series. A failure costs the series only. Hardcover's
name wins over the DNB's, because the completeness check looks a series up by it.
For the same reason `_bare_name` drops the words German publishers put around a name
("Ein Fall für Tommy Bergmann", "Die Marshall-Grade-Reihe"): Hardcover files most
series without them.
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
  media and tracks with it. A scanned music barcode asks it too (see
  **Metadata pipeline** below). It is a lookup of a *release*, not of a title, which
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
  is filed until the user confirms. The confirm answers with a card in the place of
  the confirm card, and with its toast in `HX-Trigger`: `added`, `wishlisted`,
  `duplicate`, `promoted` or `restored`. A refusal is the same confirm card with the
  reason and what was typed, at status 200, because htmx swaps no 4xx; a location
  that is gone is dropped from it, since every later try would be refused too.
  A page can hold two unconfirmed cards of one barcode, so nothing in the card has an
  id: a search finds its results slot by its place. Existing-item modes do not take this path,
  because `_find_item_by_barcode` cannot see a magazine issue. Shelf Fill calls
  the same dispatch, so it renders the card. A confirm there files the issue on the
  shelf without a position; Shelf Fill places only an owned issue rescanned with its
  add-on (the `duplicate` card).
  **An issue without a barcode** (#312) is typed on `/periodicals/add` or in Scan's
  Add by hand and posted to `/api/periodicals/issues`; `/periodicals/issue/{item_id}`
  edits one, scanned or not, and gives a plain magazine its publication. These
  routes belong to the Periodicals feature, while the 977 flow stays on without it.
  Both ways of adding go through `services/periodical_issues.file_issue`, so a
  duplicate, a wish and an issue in Trash get one answer. An add fills in what
  a publication lacks and never renames it, and refuses the ISSN of a publication
  with another title. In an edit another title with the same ISSN, or with none
  stored, renames the publication, unless one with that title is here: then the
  issue moves there (`periodical_issues._publication_after_edit`). Only this form
  renames: a scan's card proposes the stored title, and its confirm refuses another
  one. `drawn_title` and `drawn_issn` keep an old form from undoing a rename. Refusals go to the form's own
  message place. The editor role is read again under the write lock
  (`membership.actor_may_edit`). **Look up title** uses `periodical_scan.resolve_issn`,
  the lookup of a scan.
  A later scan of such an issue joins it: a confirm that matches it saves the
  barcode there. If nothing matches for sure, but an issue here could be the
  scanned one, the confirm is refused with a question, and its `join` field carries
  the answer (`periodical_records.issues_to_ask_about`). That is an issue without a
  barcode that nothing contradicts, or one scanned before
  (`could_be_scanned_again`): not two add-ons, nothing contradicts, and the volume,
  number or label agrees. One in Trash is asked about by that same rule, and only
  the answer restores it. The question is part of the confirm card, so it reaches
  every way that ends in that card; the API answers `needs_choice` before it. After `new` only an
  issue with this very barcode is the same one.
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
The table names a source for each row and marks the prefixes a real book proved:
a single match under any other prefix, or beside a candidate whose lookup was
refused, resolves as `unproved` and is shown for
confirmation, never filed by itself. In Add and Wishlist a picked type outside
the book family skips the interception (`applies_to_pick`), except for
Scholastic's prefix; the modes for existing items ignore the pick.

**A scan can stop before it writes** (#340). With *Check before adding* on, the Scan
form sends `check=1`, and in Add and Wishlist mode `items.scan_isbn` sets
`request.state.scan_check` (`scan_check.start`). Nothing else sets it: a pick on a
choice card, Shelf Fill and a direct call of `scan_isbn` file at once. The lookup runs
as always. Each function that would then file the item looks at
`scan_check.active(request)` first and answers with `routers/scan_check.answer`
instead: the `scan_check` card, or the normal duplicate card if the item is owned.
`scan_check.held` does the same for an item found before the lookup, so that a wish is
not bought by the scan. The card holds everything Add needs in a **signed ticket**
(`services/scan_check.py`): the scan's own mode, location, tags and status, the name of
the filing function and its arguments. It is a JWT under a key of its own, valid for two hours for one
person, library, reader and session, and 256 KB at most. No table and no `scan_log` row is written.
**`POST /api/scan/add`** takes the ticket alone and calls that same function, without the
stop. So the result is the one a plain scan gives, with no second metadata lookup, and
the function's duplicate check under the write lock makes a second press harmless. The
functions are `items_book_scan.file_book`, `items_game_scan.file_game`,
`items_film_scan.file_film`, `items_music_scan.file_scan`, `items_board_games._file_game`
and `scan_check._buy`; their arguments must survive JSON. A music release too large for
a ticket gets the choice card with that one release, whose pick looks it up again.
The browser loads the card's picture from the provider itself
(`scan_check.cover_address`, allow-listed hosts only). For music the address is the Cover
Art Archive's small front image, built by `musicbrainz.front_cover_url` when the release
lookup says `cover-art-archive.front`. It costs the server no request.

UPCs go to **UPC Item DB** (`services/upcitemdb.py`) for a retail product,
then TMDb (film or TV), IGDB (game) or MusicBrainz (music). The endpoint is
`config.upc_lookup_url()`, read at call time and overridable with `SHELF_UPC_LOOKUP_URL`; pacing is keyed
on the URL's *host*, so an override to a local address is unpaced by design.
The E2E suite exercises this leg against a local stub rather than the live
trial API, and the live endpoint is checked separately by `make test-contract`
— see **Testing** below. **Which provider is asked is decided by
`services/detect.py`, not by the scan form's dropdown** — the product record
is fetched once, above the fork, precisely so detection can read it. The
dropdown is an input to that decision, not an oracle over it.

**Music forks off to `routers/items_music_scan.py`**, which `_scan_upc` enters
at three points, all below its barcode-only duplicate check, so a disc already
on the shelf costs no lookup:

1. **An explicit music hint** (vinyl, cassette, CD, digital music) —
   `route_scan` asks MusicBrainz by barcode *before* UPC Item DB. A barcode is
   an exact identifier there, so no title ladder runs.
2. **Detected music** — `route_after_lookup`, after UPC Item DB and
   `detect.py` have resolved a music type, asks MusicBrainz before the film
   ladder.
3. **Auto with no UPC Item DB record** — `route_after_lookup` asks once and
   keeps only releases whose own format is a music format.

**One MusicBrainz request per scan.** Entry 1 keeps a miss or a failure on
`request.state.scan_musicbrainz`, and entry 2 reuses it rather than asking
again. Entry 1 does not end the scan on a miss, so detection can still
overrule a wrong hint. One release is fetched in full and filed through
`music.insert_release_item` — the same add sequence Explore → Music uses, with
the item and its `music_releases` row in one transaction. Several releases
render a choice card (`fragments/music_scan_choices.html`) and file nothing:
a release MBID is a pressing identity, unique across every household, so
taking the first could claim another household's slot. The card's **Add**
posts to `POST /api/music/scan-add`, or to `POST /api/shelf-fill/music-pick`
from Shelf Fill; both call `items_music_scan.pick_release`. A release another
household already holds is filed *unbound* — the item, no release row — and
the card names nobody. A miss or a failure files the UPC Item DB title, with
its `enrich_status` and `enrich_provider` set to MusicBrainz; with no title
either, the ordinary not-found card renders. None of this is gated on the Music feature: the
`music_releases` row is data, and turning Music on later shows it.

Two classes of scan are filed under their cleaned retail title with no
metadata request at all, and they are decided by different things. The first
is a resolved media type with **no** metadata provider. Music is no longer one:
it forks off above, and only a music scan with no title from either source
falls through to here, where it meets the not-found card. The map is
`UPC_METADATA_PROVIDERS` in `services/title_lookup.py` (`routers/items_common.py`
re-exports it), deliberately *not* `covers.MEDIA_TYPE_PROVIDERS`: that one falls unrecognised types through to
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
above would happily send it to TMDb; the film tail
(`items_film_scan.scan_film`) declines instead, because the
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
until a provider answers (the film path can then send up to two follow-up
requests, below). Only the film path climbs that ladder. The game path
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

The film path no longer takes the first hit either. `_scan_upc` hands
everything that files like a film to `routers/items_film_scan.py`
(`scan_film`), below the video-game fork: the hardware decline, the
no-provider types and the TMDb ladder. Its rungs are
`upcitemdb.film_queries`: `search_queries` over the retail title's first
field (split on `_FIELD_BREAK`, as `game_title_fields` does), because listings
append genre words after a double space. When the cleaned first field has a
spaced dash (`' - '` or `' – '`, never `:` or `' / '`), `film_queries` appends a
**tail rung** last: the text after the first dash
(`upcitemdb.film_head_and_tail`; `Fight Club` in `Mill Creek - Fight Club`,
where listings put a publisher first, #259). It is film-only — games and music
share `search_queries` and never see it — and it is not subject to the
`MIN_SOLO_WORD` floor, because nothing it finds can be filed on it alone (see
the union below). The ladder is
`title_lookup.film_ladder`. It asks `tmdb.search_movies` for each rung's whole
first page and stops climbing at the **first rung with results**, whether or
not any of them agrees. `title_lookup.select_film` then applies
`title_match.film_title_agrees`, which compares each candidate with
`queries[0]`, the whole cleaned title, **never the rung that answered**: a
short rung can be another film's whole title (`The Matrix` is a rung of `The
Matrix Reloaded`). Agreement is key equality (`_film_key`: `_game_key`, with a lone `s` joined
onto the word before it, since listings write *Momma's* as `Momma s`), not a
similarity score, because
*Aliens* scores close to *Alien*. A query with no `:` also agrees with the part
of a candidate before its first `:`, because retail listings drop subtitles;
when any candidate's whole title is equal (`film_title_equal`), only those
count, so `Goodfellas` does not tie with *GoodFellas: Behind Closed Doors*.
Exactly one agreeing film is filed; several agreeing films are narrowed by a
single bracketed year on the raw retail title (`(2004)`), read before
`clean_title` strips brackets.

Two follow-up requests can run after the climb stops, each at most once per
scan, each through `tmdb.search_movies` and so paced by `outbound.fetch` like
the rungs (+1 TMDb request each, on top of the rungs):

- **Head-rung union (#259).** The *head* is the text before the whole title's
  first spaced dash (`film_head_and_tail`), not rung 2: rung 2 also splits on
  `:` and `' / '`, so for `Foo: Bar - Baz` rung 2 is `Foo`, the head is
  `Foo: Bar`, and the union fires only if the first rung with results is the
  one equal to the head (there, rung 3, and only after `Foo` found nothing). When the answering rung is the head, no film is picked, and
  the tail has not been sent, the tail is searched and `select_film` re-runs
  over the head's films then the tail's, deduplicated by `tmdb_id`
  (`title_lookup._union`; a film with no id is always kept). The union is
  **choice-only**: its films are ranked and *offered* on the choice card, and
  none is filed, not even a tail film that agrees with the whole title
  (`Mill Creek: Fight Club`), because the head already left the scan
  undecided (`G46`). A tail reached as an ordinary rung, every earlier rung
  having missed, still files an agreeing film (#252). A tail search that is
  not a non-empty `found` leaves the head's choices.
- **Page-2 confirmation (#256).** When there is a pick and its rung reported
  `total_pages > 1`, page 2 of that rung is fetched and `select_film` re-runs
  over page 1 plus page 2. A second agreeing film turns the pick into a choice
  unless the bracketed year decides. Page 2 can confirm the pick but not
  replace it: a pick that is not page 1's stands only when a unique bracketed
  year chose it (`_year_decides`), so a page-2 exact title beside a page-1
  subtitle match is a choice. `total_pages` reaches the ladder through
  `search_movies`' `on_total_pages` callback, beside the list payload rather
  than inside it (`G45`); a search that never reports it reads as one page.
  Page 2 `no_match` or empty keeps the pick; `search_movies` also reports an
  unreadable 200 body as `no_match`, so that keeps it too. Page 2 `rejected`,
  `rate_limited`, `transport_failed` or raising **drops the pick** and renders
  the choices from before the request: an unconfirmed pick is a doubtful one
  (`G46`).

In both cases `FilmMatch.result` stays the answering rung's page-1 record, so
the card's `enrich_status` does not change. Anything else renders the
`film_choice` card
(`fragments/dvd_search_results.html` with `from_scan`) and files nothing,
for the same reason the music path's choice card does (`G46`, `G74`). The
card lists agreeing films first, and its last button files `queries[0]` with
no TMDb id. A picked film gets `tmdb.movie_details` (`/movie/{id}` with
credits), which fills `authors` from the directors and `duration_mins` from
the runtime. A details failure keeps the search hit's own fields and adds no
notice: the film itself was found. The card's **Add** posts to `POST
/api/dvds/add`, which with a barcode calls `items_film_scan.pick_film` and so
dedupes on the barcode like any scan; from Shelf Fill it posts to `POST
/api/shelf-fill/film-pick`, which calls the same function and then places the
item, so the pick keeps its shelf position. `/api/dvds/add` with no barcode
(the title search) also stores director and runtime from `movie_details`.

**The TV branch (#276).** A TV season or series files as a `dvd` item through
the same `file_film` funnel; there is no TV media type and no schema change.
`tmdb.py` adds `search_tv` (`/search/tv`, a list payload, `total_pages` through
the same `on_total_pages` callback), `tv_details` (`/tv/{id}`, with the
creators and the season list) and `season_details` (`/tv/{id}/season/{n}`,
whose `duration_mins` is the sum of the episodes' runtimes only when every
episode has one — a partial sum is a wrong number, `G46`). The film ladder
always runs first; what follows depends on the title:

- **A season marker.** `upcitemdb.season_marker` reads an end-of-title
  marker off `queries[0]` (`Season 1`, `Season Two`, `Complete Second Season`,
  `Series 3`, `The Complete Series`; *Season of the Witch* has none, because
  the marker must end the title). `title_lookup.tv_match` then makes at most
  three requests: `search_tv` for the series title's whole first page; for a
  **confirmed** series, `tv_details`; for a season pick, `season_details`. A
  series is confirmed only when exactly one result agrees
  (`film_title_agrees`, narrowed by `film_title_equal` as `select_film` does)
  **and** the search reported `total_pages == 1`; a search that never reports
  a page count is unconfirmed (fail closed). A confirmed series picks the
  whole series for *The Complete Series*, or the marked season when the
  series lists it (season 0, TMDb's Specials, is never a marker's pick). A TV
  pick files with no further request, and the card projects from the TV
  search's record. With no TV pick **the film ladder's pick is demoted to a
  choice**: on a marked title only a TV pick files, since a season box's
  title often agrees with a compilation film. The card lists the TV rows (the
  series' seasons and then the whole series when confirmed, else every
  series found, agreeing ones first), then the ladder's films.
- **No marker.** A film pick files exactly as before, with no TV request.
  Only a ladder that ended with choices, or whose every rung missed
  (`no_match`), asks one `title_lookup.tv_unmarked_rows` (`search_tv`, ten
  results), and its series join the card after the films as **choice-only**
  rows — never a pick, even for one exact match, because a film sharing a
  series' name is the common case. A failed ladder (`rejected`,
  `rate_limited`, `transport_failed`) asks no TV search: the same key would
  fail the same way.

Card rows are merged by `(kind, tmdb_id, season_number)` once each
(`items_film_scan._merge_rows`; a film row has no `kind` and counts as
`movie`). A TV record that is not `found` never replaces the ladder's record
and never hides a film row. Every row posts its `kind` (`movie`, `tv`,
`season`) and a season row its `season_number`; `pick_film` and
`/api/dvds/add` dispatch on it — `movie` re-fetches `movie_details`, `tv` and
`season` re-fetch through `title_lookup.tv_metadata` (`tv_details`, plus
`season_details` for a season), and any failure files the posted row's own
fields. An unknown `kind` (an old cached page) files as a film; a `season`
row without a usable number answers *Choose the season again* and files
nothing. `title_lookup.tv_fields` builds the filing dict: a season is titled
`<series> — <season name>` (the season name alone when it already starts
with the series title), a whole series `<series> (TV series)`. That suffix is
load-bearing: the no-barcode Catalog duplicate guard keys on title plus
media type, and the bare series name would collide with a same-named film.
Year, synopsis and poster prefer the season and fall back to the series;
`authors` is the series' creators; a whole series has no `duration_mins`.

Title search (`GET /api/dvds/search`) runs `search_movies` and `search_tv` as
two separate lookups and renders them as a **Films** group and a **TV
series** group, each with its own status notice, so a failure of one never
hides the other. A series row carries a **Seasons** button instead of
**Add**; it fetches `GET /api/dvds/tv/{id}/seasons`, which answers one
`tv_details` as `title_lookup.tv_rows` — one row per season, by number with
season 0 last, then the whole series — reusing the same row markup. A miss
there says *TMDb has no seasons for this series.*; a failure is the usual
notice; the route always answers 200.

**The detail-call identity invariant.** `movie_details`, `tv_details` and
`season_details` answer `found` only when the body names the record that was
requested: the body's `id` (a season's `season_number`) must be an int, not a
bool, equal to the requested one (`tmdb._identified`). An empty body, a body
with no id, another id, a string id or a non-dict body is `transport_failed`
carrying the 200, so a misrouted or cached answer for another record is never
filed under this one. The payload's id is the one the body returned.
Seller condition wording (`Sealed`, `Brand New`, `Still Sealed`, `Factory
Sealed`, and `**starred**` emphasis) is in `upcitemdb.clean_title`'s noise
list, so it never reaches a rung; bare `New` is not, or it would eat *New
Moon*.
TMDb accepts either credential type: a 32-hex v3 API Key authenticates as a
query parameter, anything else as a Bearer token, decided in one helper that
the Settings key test shares. A credential rejection is distinguishable from
an empty result set, and files the item title-only rather than silently. On both paths the
ladder stops at the first rung that reports a rejection, a rate limit or a
transport failure instead of trying a shorter query — the same credential
cannot answer differently on a shorter phrasing of the same request, and a
host that just timed out costs another round trip per retry. The film path's
two follow-up requests do not stop or re-route anything when they fail: a
failed tail search leaves the head's choices, and a failed page 2 leaves no
pick, as described above.

**Covers** (`services/covers.py`) cascade: Open Library → Hardcover → DNB →
Amazon → Google Books → PORBASE (Portuguese ISBNs only, last resort) → IGDB, with manual upload, a pasted image URL
(`services/manual_cover.py`) and a search picker. Game
and film artwork does not run the cascade — IGDB and TMDb each supply one URL
with the metadata, downloaded directly through the same allow-list and
redirect checks. **`covers._download` checks every address before it requests
it**: it follows redirects itself, at most five, and checks the final address
again before it keeps the image. `archive.org` is allowed as a redirect hop
only (`_REDIRECT_HOP_DOMAINS`, `https` only), because Open Library and the
Cover Art Archive pass through it. It is not on the allow-list, so it can
neither start a download nor supply the image.
**Every cover byte is written by `covers.store_cover`**:
it refuses a name other than `<item id>.jpg` or `preview_<isbn13>.jpg`, a body
under the floor or over `MAX_COVER_SIZE`, and anything without image magic
bytes, and writes through a temp file and `os.replace`, so a half-written
file is never served. Every download — the provider cascade, the scan
preview and the Audiobookshelf, Komga, Kavita and RomM syncs — reads through `outbound.fetch_capped`,
which stops the read once the body passes the cap instead of buffering it
first. When it follows redirects, the cap applies to the last body only. `covers.publication_lock` serialises the final file swap across threads
and processes, so a writer that passes `store_cover` its `commit` (the music
artwork choice and `cover_fill.attach`) can put the old file back when the commit fails without
undoing a newer upload. A caller holds the database write lock before it takes
this one, never the reverse. A merge passes its `commit` too
(`item_merge.copy_cover`). Every `cover_path` write goes through `covers.set_item_cover`, except
the remove route and two that use `update_item_fields`: a merge and the edit
form's upload. Its required `touch` says whether the write stamps
`updated_at` — a user's cover verb does, a sync or add flow does not — and
Cover Review's queue order depends on that. (`tests/test_cover_single_writer.py`
and `tests/test_item_write.py` pin both funnels.)

**An automatic cover is only ever added to an item that still has none, and
only when what it was found by is still true** (`services/cover_fill.py`). A
job reads the item (`cover_fill.read`), keeps the image in memory
(`covers.Staged`, the `into` of a download), and hands both to
`cover_fill.attach`. That reads the item again under the write lock, and drops
the image unless the item is live, has no cover, and has the same cover file
and the same "no cover" answer as before. The file counts as well as the
column because the picker writes the file first. These must also be unchanged:

| The image was found by | Must be unchanged |
|---|---|
| a hint, the ISBN, the ASIN, LibraryThing | `isbn`, `asin`, `media_type` |
| the title search | the same three, `title` and `authors` |
| the Audiobookshelf record | `abs_id` |
| the Hardcover book | `hardcover_book_id`, `media_type` |
| the BGG game | `bgg_id`, `media_type` |
| the Komga book, the Kavita book, the RomM game, the music release | `media_type` |

So a small title edit after a scan does not cost a cover found by its ISBN. An
ISBN found by the title search follows the same rule (`cover_fill.store_isbn`).
A dropped image is logged at INFO and not searched for again.

A job that waits carries the item as it was when it was chosen; read later, an
answer given meanwhile would look like the start. Every queued job carries the
cover file and the "no cover" answer, also into a retry, and with an image hint
the ISBN, ASIN and type the hint was found for as well. Each cover of a
Hardcover import that does not overwrite carries its first reading. When a
carried value changed, the job is dropped with no request.

Two kinds of writer stay outside the rule: a person's own choice, where the last one wins, and the
request that adds the item and downloads its cover itself. A Hardcover import
set to overwrite replaces covers on purpose.

**A fetched synopsis follows the same idea** (`services/synopsis.py`), for the
item page's button and for the bulk fill. `synopsis.read` gives what the lookup
searches by and checks answers with, and `synopsis.store_if_empty` reads the item
again under the write lock. It writes only when the item is live, has no synopsis,
and has the same `isbn`, `title`, `subtitle`, `authors` and `media_type`. An item
that got a synopsis meanwhile counts as found and keeps it. After a search that found
nothing, `store_if_empty` is called without a text and only reads the item again. It
writes nothing then, so it does not wait for the write lock. The bulk fill reads each
item just before its lookup, so one filled earlier in the run is not searched for.

**What a search answer must prove** depends on what is taken from it. The author
must match first (`authors.matches`), wherever the item has one.

| Taken from the answer | Belongs to | What it must prove | Where |
|---|---|---|---|
| ISBN, publisher, year, pages, language, cover | one edition, the same for all | the record the ISBN came from has the item's title, and its subtitle does not contradict the work's | `openlibrary.answer_for` |
| Author, and the work's cover (`openlibrary.cover_without_isbn` says when) | the work | one name of the work or the edition is the item's title | `openlibrary.answer_for` |
| Anything of the two rows above | | the answers do not hold several books of the author that the title fits | `openlibrary.find_book` |
| All details, found by a printed ISBN | the edition in the photo | the title agrees, and no other volume is named in title or subtitle, by Hardcover's added record either | `title_match.titles_agree`, `record_names_another_volume` |
| Synopsis | the work | an ISBN in common, or a name of the book | `synopsis.usable_answers` |

A synopsis is the same for every edition, and a person can read and replace it, so
it accepts more than an ISBN does. The text found by the item's own ISBN comes first
and is not checked. After that `usable_answers` judges each answer of one provider,
in this order. On both sides the title includes the subtitle from the separate field,
unless it already ends with it or the two are the same (`title_match.names`). A
bracket at the end that holds only an edition or a format is left out, and one with
the item's own series and its number counts as that volume (`title_match.plain_title`).
A bracket with a volume alone or with other words stays part of the title.

1. One of its ISBNs is the item's: yes.
2. It is another book of the same series (`title_match.another_of_the_series`), or
   it has the same words and another number (`another_number`): no. This comes before
   the other names, because an edition of volume 2 may bear the name of volume 1.
3. A Hardcover alternative title, or the fullest name of Open Library's edition,
   equals the item's title: yes. But no, when the work's own title names another
   volume ("One Piece, Vol. 2: Buggy the Clown").
4. The title was made from a file name, and without the author's words, and with the
   stored subtitle, it is the answer's title: yes. Without that subtitle: cannot tell.
5. `title_match.names_one_book` compares the two titles: yes, no or cannot tell. The
   same words in another order are "cannot tell". Where it says no, the bare title of
   an edition, or for an item without an author most of the words, still make it
   "cannot tell".

**A yes comes before "cannot tell".** When any answer is a yes, only those are used.
If none of them has a text, the next provider is asked, because an unsure answer
beside a record of the right book is probably another book. Without a yes the unsure
ones are used, but not where the answers, refused ones included, hold a second book
of that main title that could be meant (`no_other_fits`). No request is made for the
text of an answer that is not used.

A stored subtitle may only give the place in a series ("Book 1 of The Wheel of
Time"). `title_match.place_keys` knows such a phrase by the item's `series_name`, or
by its form, and reads it as the volume and nothing else. So the answer with "A
Novel" is still the book, and the one with "Book 2 of …" is not.

When no text was found, the button's reply carries `closest`, a sentence that names
the first refused answer of Hardcover or Google Books that is by the item's author
and had a text. Open Library is left out, because learning whether its answer has a
text costs a request. The bulk fill names none.

Misses are retried by a background **cover queue**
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
media type (`covers.search_covers`): `dvd` → TMDb's poster set for the film
(films only: a TV season or series searches `search_movies` by its filed title
too, so it finds a film's posters or none — TV posters are not searched),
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
goes through `_download`'s allow-list check, on every hop, when the user picks it.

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
first (physical tables, so a trashed copy, a departed copy or a copy of a
trashed item is still found and reported), then the ISBN and UPC reads. The ISBN
read looks for every form an old row may hold (`isbn_holder`, see the write
funnels below). Its result is the item row
plus `copy_id`, `copy_number`, `copy_location_id`, `copy_location_name`,
`copy_in_trash`, `copy_left_on` and `copy_left_reason`, all empty unless a copy barcode matched. Inventory and Move
relocate that copy alone (and clear its `missing_since` mark), Lookup names it, Add and Wishlist report the
existing item before any provider lookup, and Lend, Return and Quick Rate act
on the item. The ISBN read orders its rows live before trashed, then a row that
can sit on a shelf before an `ebook` or a row with an `abs_id`, then the row
stored under the ISBN-13, then by id. The UPC read orders live before trashed,
then owned before not owned, then by id, because items of two types can share a
barcode; Add's own look puts the chosen type before all of that. It
is an order and not a filter, so an ebook alone still resolves. Shelf Fill passes
`shelf_hint`, its media-type choice, and the read then picks by type instead,
live before trashed. It may answer "no match", and Add then files the physical
edition. The other modes get an order and not a filter because they have no Add
path: a lone digital record must still resolve, or the scan would report a miss.
The existing cards carry the
copy in their `data-scan-detail` text, and a trashed copy of a live item uses
the `in_trash` card with a Trash link in place of the item-restore form.
A departed copy has a status of its own, `copy_left`, because it is not in
Trash. Every mode and Shelf Fill answer its label through
`scan_copy_left.report`, after the Trash check and before their own action, so
the mode does nothing. An Inventory scan inside an open audit is recorded first,
and the report lists it under Unexpected.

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
message to `Done`, so a blank pill is unreachable from any caller. The toast
shortens a title over 80 characters to 79 and an ellipsis, so a long title
cannot push the detail line off the screen; the scan card itself still shows
the whole title.

`scanCardOutcome` has one rule above the three lists: a card marked
`data-shelf-fill-unplaced`, an item filed without its position, is a warning
whatever its status says. A scan reply that holds no card is a failure on both
paths and is never inserted. An expired session is the usual cause, and each
path sees it differently. A typed scan goes through htmx and gets the 401 with
`HX-Redirect`. `app.js` refuses it at `htmx:beforeOnLoad`, before htmx reads that
header, so the page, its results and an open choice card stay. A pick on a card
and Shelf Fill's **Look up again** are treated the same. So is an Add from elsewhere
on the page, **Add** on a title search result or **Add by hand**: otherwise the text
in the panel would be lost and the next code would be typed into the sign-in page.
`isAddToResults` recognises those requests at `htmx:beforeSend`: not a GET, not sent
by the barcode form, and aimed at that form's results list. They are kept in a set of
their own, because the set of scans also decides *Scan failed* at `htmx:beforeSwap`,
and a reply to an Add without a card is no failed scan. While unsent scans exist
only in memory, so is every other htmx request on the page (the scan queue,
below). The camera uses
`fetch()`, which follows the 303 to the sign-in page's 200, so both `onScan`
functions test `resp.redirected` (or a 401) before `resp.ok`. Every path says
*You are signed out. Sign in and try again.*, and the camera overlay adds a link
to `/login`. Any other reply without a card says *Scan failed*.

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
lookup was what failed, so what reaches here is mostly an enrichment-leg failure on
an item that was filed anyway. The `offline` arm therefore belongs to the
**added** card. Two branches also render it on the `not_found` card, which keeps
the manual-add form: a music scan whose MusicBrainz lookup failed, and a Board
Game scan that could not reach GameUPC or BGG. Both set `names_provider`, because
the state is that of the one provider they name. Every other branch turns a
status-less transport failure into the connectivity card first. `unavailable` is the deliberate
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
four catalog **search** functions (`openlibrary.search_books`,
`tmdb.search_movies`, `tmdb.search_tv`, `igdb.search_games`), `igdb.search_game_art` and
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
`outbound.acquire` and send the request themselves, then run the response
they already hold through `classify_response`. Open Library answers
`/isbn/…` with a redirect, so it passes its response to `outbound.follow` first. A transport failure — a dead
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
instead of failing the scan. **One odd field is not an unreadable body.** For
Open Library, Google Books and Hardcover a title is required. Any other field of
the wrong type is left out, and a list entry of the wrong type is skipped. The
readers in `services/provider_fields.py` do this; they never raise and never
convert a value to another type. They change a text in one way: a lone surrogate
(half of a pair, legal in JSON) is dropped, because it cannot be stored or sent. A
text with nothing else in it counts as missing. Google can send a volume number as
text, so `googlebooks.py` converts that one itself, and only when the whole text is a
plain number: "1-3" gives no position, and the series name stays.
Open Library's follow-up work and author requests sit outside that guard on purpose: they run after the edition is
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
get throttled. **A followed redirect waits its turn too**, at its own host: a
client sends each request unfollowed, and `outbound.follow` calls `acquire`
before every hop. `fetch` and `fetch_capped` do that for a caller that passes
`follow_redirects=True`, and the whole chain is then one attempt: a transient
failure on any hop starts it again from the first address. `api.audnex.us` runs at 1 req/s (it reports 300 per minute;
its self-hosted README documents 100). The daily release-radar pass rides the same
`api.hardcover.app` interval as every other Hardcover call. So does the lookup of
missing series (`routers/hardcover.py`): it allows one run for each library, and
holds which libraries are running and where a run stopped in memory, which is
enough because Shelf is one server process. A start names its page's owner like every
event stream, so Auth refuses one from a page of another library. Retries honour a server's `Retry-After` up to a fixed ceiling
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

**The confirm reply has three lists**: `added`, `skipped` and `to_check`. A row is
in `to_check` when its printed ISBN belongs to a wish that seems to be for another book, or
to an item in Trash that does (`_other_book_in_trash`, asked only when no lookup knew the ISBN). The
entry names the row by its place in the request, and the wish (`wish`) or the item in Trash
(`trashed`) by id and full title;
the sentence for the user is in the template. The page keeps those rows in the review
list, without their ISBN, and drops all others. When a new photo has replaced the
list meanwhile, the notice names them instead. A row whose title finds a live item, while
its printed ISBN is that of the same book in Trash, is `skipped` with `in_trash: true`,
and nothing is restored.

**Every model answer becomes rows or a `VisionError`.** An empty list is a
valid result: the model found nothing. Each adapter first checks its own
provider's reply around the text (an "unexpected response" when that is not as
expected). The text then goes through one decoder (`_decode_books`) and one
shape rule (`_clean`): a bare list or a `books` list becomes rows, and any
other shape is an "unreadable response" instead of "no books". An entry that
cannot be used is skipped without losing the others.

**Tile results are merged on the shared title key.** `vision.merge_tile_books`
compares titles by `title_match.title_key`, the key behind every check in that
module: it keeps the letters and digits of every script, and drops an accent
only where a title may be written without it. A mark between two digits separates
two numbers, so volume 1.5 is not volume 15. Two rows are one book when their
authors and ISBNs do not conflict, their numbers are the same in the same order
(`key_numbers`; a number on one side only is a difference), and `keys_match`
accepts the keys. That is a near match in an alphabet, to absorb a misread
letter, and only equality in Chinese, Japanese and Korean, where one character
can be the whole difference between two volumes. Two different number words at
the same place are never taken for a misread letter, so "Ready Player One" and
"Ready Player Two" stay two rows. When both titles have a subtitle after a colon,
the two must also be alike by themselves (`title_match.subtitles_differ`): the same
words, one the start of the other as in a cut-off reading, or a near match. A long
series name would outvote a short subtitle otherwise. An empty key never matches. The
rule prefers an extra row to a lost one: the user can delete a row, but never
sees a book that was merged away. When several tiles go in one request, the
model is also asked to merge duplicates, before this rule runs.

**A stored image size is not trusted.** `tiling.stored_long_edge` reads one
that cannot work (not a plain whole number, or under 256) as the default, and
one over 100000 as 100000. The planner and the Settings form both use it, so
the form never posts such a value back; the save route
(`tiling.submitted_long_edge`) refuses a size of the chosen provider that is outside
the range. The card posts the hidden provider's size too: a bad one there is not
stored, and the stored size stays.

**The page drops late results by photo generation.** Each new photo bumps a
counter, and both a read and an add compare it after waiting, so an older
request writes nothing to a newer photo's page. A late add still reports its
outcome as a toast.

What that pipeline is depends on the row's media type. The book family goes to
Open Library on title and author and is handed to the cover queue. A row typed
DVD or Video Game goes instead through `services/title_lookup.py`, the
media-typed metadata adapter, to TMDb or IGDB — asked for a single result, and
trusted only when `title_match.titles_match_exactly` accepts it. That guard is
deliberately stricter than the printed ISBN's `titles_agree`, which strips a
`": subtitle"` tail and would therefore accept *Dune* for *Dune: Part Two*.
A row whose lookup was declined is reported as such, distinctly from one that
was never eligible. Anything else (a CD, for want of a music provider) is
filed title-only with no outbound request at all.

**A title search answer must name the book.** Open Library's `title` parameter
matches words over the titles of a work's editions, so the usual wrong answer
has *more* words than the row: another volume, or a longer title by the same
author. After the author check, `openlibrary.answer_for(title, result)` compares
the row's title with every name of the work and of the edition returned (a
record with a subtitle has two names):

- none equal: the answer is refused whole. When this happens to every answer by
  the row's author, the row is reported as declined.
- one equal, but none of the record the ISBN came from: the right work in
  another edition or volume, so only what is true of the work is used: its
  author, and its cover. That record is the edition when it has both an ISBN and
  a title, otherwise the work.
- one equal there too: accepted.

`title_match.search_title_agrees` decides "equal": the folded titles with roman
numerals as digits, or the same with English number words as digits ("1984" is
*Nineteen Eighty-Four*). It is equality and not `titles_agree`, whose near match
and subtitle rule would accept *Aliens* for "Alien" and *Dune: House Atreides*
for "Dune". Where it says no, `title_match.edition_agrees` is asked about a name that
only adds something to the row's title, or leaves something out. The main titles must
be equal by the same rule, and the addition may be an edition or a format in brackets,
or the place in a series with a name of its own ("Children of Dune (Dune Chronicles,
Book 3)"). A name of the **edition** may also have a subtitle that the row lacks, or
the other way round, because the work already has the row's title; the author must
have been checked, and the subtitle must not be the title of another answer. Refused
stay a volume without a series name, two volumes that differ, a number in a series
named like the book ("Saga (Saga, Book 2)"), a box, and a book about the book. Both
rules fail closed. `_search_isbn_for_item` applies the same two checks
for the cover queue, CSV imports and the retry button.

**Two records can share a title and be two books.** Open Library has works by one
author that are all called "Dune", and an edition *Dune: House Atreides* filed under
the work "Dune House Corrino". Two rules refuse an ISBN there. Both compare
subtitles with `title_match.subtitles_contradict`:

- `answer_for` drops the edition's details when its subtitle and the work's name two
  books, unless the row's title is the edition's full name. A translated edition has
  a translated subtitle. So an edition that is not in English, of a work that has
  other languages too, is dropped only when the two have a word in common.
- `find_book` refuses an answer when the answers by its author hold two different
  books called like the row, and the row names no subtitle or volume
  (`_one_of_several`). Nothing of it is used, its cover neither: it may be that of
  the other book. At least one of the two subtitles must be a work's own. Those of
  editions alone prove nothing, because one book is sold with several. A second
  record of the same book has no contradicting subtitle and costs nothing.

**ISBN, publisher, year, language and cover come from one edition.** A search
answers works, and the work's `publisher`, `isbn` and `language` are pools over
all its editions. So `_search` also asks for the publisher, year, language and
cover of the one edition that Open Library returns with each work (`editions`),
and `_edition_details` takes them all from there. It costs no request.

- Open Library prefers a scanned edition, often one from before ISBNs. The search
  therefore asks for works and editions with an ISBN (`isbn=*`). Only when that
  gives no answer does a second search ask without it, for a book that never had
  one. The synopsis lookup stores no edition and never asks for an ISBN.
- What the edition does not say stays empty. A work with a single edition is that
  edition, so there the work's record fills the gaps. No field gives an edition's
  pages, so only such a work has a number of pages.
- An edition without an ISBN, of a work with several that has some: the answer
  keeps one of those ISBNs and says nothing else of its edition.
- Photo Intake keeps an ISBN read from the photo. Then an answer with another
  ISBN gives the author and the cover only.
- The cover job takes the edition's picture first for an item that has an ISBN. For
  one without, nobody chose the edition, and its picture may be a scanned title
  page, so the work's goes first (`cover_without_isbn`). Open Library does not say
  which language that one is in. In a search that is not in English, or when only
  the edition has the item's title, the edition's stays first.
- The work's year is `first_published`. The title search shows it under that name
  and nothing stores it. An edition with another name than the work is shown by
  its own (`edition_title`), because **Add** looks the ISBN up and stores that one.

Hardcover's ISBN lookup and its library import take the year from the edition's
date too. `release_year`, the year of the book's first edition, stands in only
where the edition has no date. Its *search* still gives a work: **Add to Wishlist**
in Discover stores the first ISBN of the book beside the work's year and pages.

Both callers go through `openlibrary.find_book`, which asks the questions above and
applies the author check and `answers_for`. With an author, the answers
after a refused one are still tried. **Without an author the search ends at the
first answer refused by its title.** Seen live: "Война и мир" was answered first
by the novel under a double title, which is refused, and then by lectures about
it, which differ only in the subtitle. Only an author could tell those apart.

**A title in another form is asked about last.** When both searches gave nothing,
and the row has an author, `_in_another_form` reads the same answers again with
`title_forms.is_form_of`. Only when that gives nothing either does a third search ask
a shorter question (`title_forms.shorter`): without the brackets at the end, without
the name of a volume, or "Naruto 1" for "Naruto, Vol. 1". Its answers are judged by
the whole title, by the strict rules first. So a row that the strict rules find gets
the same answer as before and sends nothing more. `is_form_of` accepts:

- the same volume of the same series. "Vol.", "Volume" and "Tome" are one kind, "Book"
  and "Part" are others, and a number alone fits any, unless the answers hold both a
  "Vol. 1" and a "Book 1". A volume name has to be the same on both sides. An edition
  without one is taken for a row with one only if no other answer is that volume.
- the title behind the name of its series, when the answer's own names mention that
  series or another answer has its name as the title.
- "The Hunger Games (The Hunger Games, #1)" for a book with that title. Number 2 of
  such a series is not taken, and neither is a book whose parts are among the answers:
  *The Lord of the Rings* is no first book.

There is no list of words that make another book ("Compendium", "Coloring Book",
"Includes Vols. 1, 2 & 3"), because it would never end. Any addition refuses the
edition, unless it is a note about the series or a format in `_HARMLESS`. The price is
that "One Piece Volume 14: Baroque Works" is not found for "One Piece, Vol. 14".

An edition that is not in the search language is left out here. When Open Library does
not name the language, the ISBN has to come from where the language is spoken, and the
word for the volume must not be foreign ("Tome 1"). `best_answer` picks among the
answers of `find_book`, for Photo Intake and the missing covers alike: the first in the
search language, or else the first. An author in another
script counts as the row's (`authors.in_another_script`): Open Library was asked for
"Masashi Kishimoto" and answers with "岸本斉史", because it knows both names and shows
one. `authors.matches` can only say no to that, and to both names in one: "幸村誠 (Makoto
Yukimura)". `authors.in_two_scripts` knows those, and then the strict rules demand the
search language too. Such a record is often of a translation with the same title.

**A row for one volume never gets a book with several.** The strict rules let an edition
add something in brackets or as a subtitle, and for a volume that may be "(VIZBIG
Edition)" or "Vol. 1-3". So `volume_check.refuses` is asked about every answer they
accept. It refuses a book that says it holds several volumes, and "Book 1" for "Vol. 1".
Another binding ("Deluxe", "Library Edition") is refused too, unless there is no plain
edition and it is one volume: a "Book 1" of a novel, or 100 to 299 pages.

Some thick books do not say so: Open Library calls a 528-page VIZBIG book just "Dragon
Ball Z, Vol. 1". So 500 pages are too many for a volume by an author in Chinese, Japanese
or Korean script, but not for a "Book" or a "Part" (*1Q84*). A thin record beside it is
taken only when two records have the pages of one volume, or when its pages are not known:
page numbers are often wrong, and "the thinner one" took 24 pages instead of a novel. An
author in Latin letters is never judged by pages.

When only such books were accepted, the same answers are read again for another form of
the title, before anything more is asked. A row that names the thick edition itself is
not checked. A row that gives two places in one series ("Naruto, Vol. 1 (Naruto, #2)") is
not searched at all.

The synopsis lookup asks Open Library the shorter question too. Its own rules judge the
answers (`usable_answers`, which asks `volume_check.refuses` too), and `is_form_of` is
asked when they leave none. The language does not matter there, because the text
belongs to the work.

**A refused printed ISBN stays refused.** When the ISBN lookup names another
book or volume, the row counts as declined whatever the title search finds next,
unless that finds the book. Confirm drops every search answer that carries that ISBN. Later,
`resolve_missing_cover` never writes an ISBN to an item whose `source` is
`photo_intake`, and never downloads a cover by one that it found. The item
records no refusal, but the source is enough: confirm has already run the same
search for it. So an Archive Update keeps that source on the item
(`archive_match.withheld_columns`); any other source is still overwritten.

**Invariant: non-book rows are enriched by a direct provider lookup and a
direct cover download, and they bypass the cover queue by design.** The queue's
`resolve_missing_cover` falls back to a title search for books, and then stores
the ISBN it found — that once wrote a novel's cover *and* its ISBN onto a
cover-less DVD row. The search now needs a matching title, but that does not
help here: a film and the novel it was made from share theirs.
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

**Work a request starts and does not wait for** goes through
`background.spawn()` (`app/background.py`): the cover hand-off after a CSV
import or a photo confirm, and the push of a reading state to Hardcover. It
holds a reference until the task ends and logs a failure at ERROR with its
traceback, so it shows in Settings → Logs. The task copies the caller's context,
and with it the household and user scope. `tests/test_background_spawn.py`
refuses a bare `create_task` or `ensure_future` whose result is dropped.

The scheduled passes and the cover worker are different. They are started in the
app lifespan, and each scheduled pass polls every 5 minutes and reads its
schedule from `settings`: Audiobookshelf sync, Hardcover reading-status sync,
overdue-loan reminder digest (ntfy / webhook via `services/notify.py`), the
wishlist price-alert pass (`services/price_alerts.py`), the release-radar pass
(`services/release_radar.py`), the optional update check
(`services/update_check.py`), plus the cover queue worker. All are plain
`asyncio` tasks in the one process. Each scheduled pass runs its body once per
household (see *Households*) — the Hardcover pass once per user, then per
household — except two. The update check runs once for the server and reads no
household table. The Audiobookshelf sync runs once per pass. Its source
is one instance-wide ABS server, and each ABS library belongs in exactly one
household, so a loop would copy every library into every household. `sync()`
instead groups the included libraries by target household (`library_targets`; a
library mapped to a household that no longer exists is skipped and counted as an
error) and writes each group inside `household_scope(hid)`. The sync is
idempotent per item — an unchanged item is neither rewritten nor re-covered, and
a same-format ISBN already present is adopted rather than inserted. Each item is
matched and written in one transaction that takes the write lock first
(`_sync_item`), so an item another writer files meanwhile is found. Its warning,
its count and the progress event come after that transaction has closed. The sync is also
isolated per library: a library whose item listing fails (a transport error, a
non-200, or a body of the wrong shape) is counted as an error, and the rest
still run. One warning per run names every library that failed this way, with
its reason.

**An Audiobookshelf pass that calls `sync()` has three outcomes**, and
`abs_last_sync` records which of them count as a run:

- **Failed: no stamp.** `sync()` raised, or returned an `{"error": …}` result.
  It returns one when `/api/libraries` answers non-200, and when every library
  it tried failed to list.
- **Partly failed: stamp.** At least one library was listed and at least one
  was not. The failed one waits for the next scheduled run or **Sync Now**.
- **Completed: stamp.** Every listing was read. Errors on single items do not
  change this, and neither does having no library to list.

**A failed Audiobookshelf pass backs off** (`Backoff` in
`app/services/retry_wait.py`). The first failure is retried at the next poll. Further
failures in a row wait 15, 30 and then 60 minutes, and stay at 60. The wait is
measured from the end of the failed run, and a poll inside it logs nothing.
The count is kept in memory, so a restart clears it, as does a scheduled run
that stamps. **Sync Now** calls `sync()` directly: it neither waits nor
changes the count. The Kavita sync has a backoff of its own of the same kind. Both
start again at zero when the address or the key is another one.
The Hardcover sync has one for each person (`Backoffs`): it counts only a pass in
which every library of that person failed, and it starts again at zero when the
token is another one. Only a digest of the token is kept for that comparison.
Loan reminders have one for each person's address and one for the server-wide
address. It ends with another address or format, and the 24-hour stamp is still
written only after a digest was accepted. The other scheduled jobs have none.

**`lifespan` owns the tasks it starts**: the seven scheduled jobs and, unless
`SHELF_DISABLE_COVER_ENRICH` is set, the cover queue worker. Each has a name.
On a normal exit and on an exception, including one raised while the tasks are
being started, it cancels every one and waits until all have finished. It then
logs at ERROR, by name, any task that had failed. The wait has no timeout: one
would return with a task still running. Tasks started by a request, such as a
**Sync Now** stream, are not in this list.

Six of the seven scheduled jobs check a feature flag (`abs_sync`, `kavita`,
`hardcover`, `lending`, `price_alerts`, `release_radar` — which also needs
`hardcover`) at the top of every pass. A disabled
job skips the pass without calling its service and without writing its
`abs_last_sync` / `kavita_last_sync` / `hc_last_sync` / `loan_reminder_last_sent` /
`price_alert_last_run` / `release_radar_last_run` stamp, so
re-enabling does not pretend a sync ran. The loop never exits: turning the
feature back on resumes it at the next five-minute wake, with no restart. The
update check has a plain switch and no feature flag. While it is off, a wake is
one small read. While it is on, it stores its time before the call, not after a
success, so a failed attempt waits a day too. The cover queue is core and has no
flag.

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
  the statuses, ratings and reads land on that user's rows. Their stamp is
  written once one household succeeds. One failure overrides that: when the
  reader's Hardcover account changed during a fetch, the pass stops for that
  reader and writes no stamp, because its token is the old account's. The next
  poll reads the new one and syncs every household. The instance token otherwise serves metadata only:
  lookups, series, synopses, Discover and the release radar.
- **Loan reminders** (`check_loan_reminders`). Nothing runs before 08:00 on the server's
  clock (`loan_reminders.too_early`). `loan_reminders.find` reads, per
  household, the loans that are overdue and those due within
  `lending_remind_days` (3; 0 is off), lent and borrowed. Overdue ones come every
  day; one due soon comes once for each due date: `soon_sent_for` on `checkouts` and
  `borrowings` holds the date that was named, written after the send and after the
  24-hour stamp. `notify_text.loan_digest` keeps the old text word for word when there
  are only overdue lent loans. They are routed by who recorded them
  (`checkouts.lent_by`, `borrowings.recorded_by`): a loan goes to its lender's
  own digest when the lender has a saved `notify_url` and is still an owner or
  member of the loan's library. Every other loan goes to the server-wide
  digest only when `notify.server_wide_reaches` holds for its library;
  otherwise it is in no digest and shows only on the Lending page. Each loan
  is in at most one digest. Each lender has their own 24-hour stamp
  (`user_settings.loan_reminder_last_sent`); a lender inside it gets nothing,
  and their loans do not fall through to the server-wide digest, whose own
  stamp throttles only the server-wide send. Loan digests carry no library
  name: a lender's digest and the server-wide one already cross libraries.

**The server-wide URL reaches a library only through a server admin**
(`notify.server_wide_reaches`): true when some user with
`is_server_admin = 1` is an `owner` or `member` of that household. A server
admin who is a viewer of the library, or not in it, does not count. All three
passes share this one rule, so the shared URL carries a library's loan
reminders, price drops and release updates under the same condition. It is a
statement about membership, not about the destination's audience: any server
admin can set that URL, including one outside the library.

**The price-alert and release-radar digests go to the library's own people**
(`notify.notify_targets`). A library's targets are the personal `notify_url`
of each owner and member, in ascending user id, then the server-wide URL when
`server_wide_reaches`. Viewers are never targets. A URL repeated after
`strip()` is listed once, and its first format wins. Each pass resolves every
library's targets, and its title label (`notify.library_label`: the
household's name when the server has more than one household, else `None`),
on one unscoped connection closed before any `household_scope` pass or send
(G3). Memberships are re-read on every pass, so a role change applies at the
next one. The digest is built for each target in its language and sent in
turn, each in its own `try`; one that raises or refuses does not stop the
rest, and the warning names only the exception type (G76). The result is one
digest per recipient per library: a person in two libraries gets two. With a
label the title reads `Shelf · <library>: …`; without one it is `Shelf: …`,
byte for byte as before. An ntfy title travels in the `X-Title` header, so a
non-ASCII one (the `·`, an accented name) is sent as one RFC 2047
encoded-word; the webhook format keeps the title in its JSON body.

**A notification is written in its reader's language, not the actor's**
(`app/services/notify_text.py`). That module holds the text of every message.
Each function takes the locale first and runs inside `i18n.speaking(locale)`,
which puts the previous locale back, so a text depends neither on the request
that caused it (a background task runs in a copy of the actor's context) nor on
the message a loop built before it. The locale is `i18n.person_locale(saved)`:
the reader's `users.language`, else `i18n.library_locale()`, and always English
with `SHELF_I18N` off. `notify_targets` returns `Target(url, fmt, locale)`. The
people who saved one URL are merged into one target: with one language between
them it is that one, else `library_locale()`. The server-wide URL adds no
language of its own, so it is `library_locale()` unless people saved it too. A
lender's own digest and a decision on a request are for one person and use that
person's locale; the server-wide loan digest uses `library_locale()`. The
Account page's test uses the reader's locale, not the browser's, so it looks
like the messages that will follow. The webhook body is always
`{title, message}`, and only words are translated: amounts and dates keep one
form.

**Borrow-request messages are sent per event, not by a pass**
(`app/services/borrow_notify.py`). A route that asked, approved or declined
returns its 303 with `borrow_notify.send` as a Starlette `BackgroundTask`, so
the send runs after the response and a slow URL (`HTTP_TIMEOUT`, 15 s a
target) never holds the form post. `plan` reads the targets on a connection
of its own, opened after the write transaction has closed (G3, G112). A new
request goes to `notify_targets` of the item's library, titled `Shelf ·
<library>: borrow request` (label per `library_label`), body `<item> —
requested by <display name>`. A decision goes to the requester's own
`notify_url` only, and only while the requester is an owner or member of
some library, the rule that let them save it; **never the server-wide URL**,
since the decision is about one person and that destination may be read
outside the library. A repeat ask (`new` false) and a cancel send nothing.
A decline made by hiding an item reaches `borrow_notify.dispatch` from an
`after_commit` callback, with no title (G196). Inside a request it joins the
response's `BackgroundTasks`, which the app-wide dependency
`borrow_notify.collect_response_tasks` hands over; with no request (a sync),
it is sent from a short-lived thread, and so is one dispatched after the
response's tasks have started (a task the request spawned keeps a copy of its
context). One transaction's declines are gathered once per request id, then
coalesced to one message per requester and library: `an item — declined`, or
`<N> requests declined`. `plan` re-counts the
still-declined rows in one query first, because a `ROLLBACK TO SAVEPOINT` does
not drop an `after_commit` callback.
Each target is sent in its own `try`, and a failure logs only the exception
type; nothing rolls back.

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
a transport failure, or an answer that cannot be read or saved, records nothing
and counts as failed, so the watch keeps its place and the next one still runs;
`rejected`, `rate_limited` or `no_credential` end the pass, and so does a locked
or full database (`sqlite3.OperationalError`), which raises. Each book dated
within the last 30 days or later (or undated, with this year's or a later
release year) and not already owned or wishlisted — by `hardcover_book_id`
anywhere, or by casefolded title in the series — is upserted into
`upcoming_releases` (`UNIQUE (watch_id, hc_book_id)`, `ON DELETE CASCADE` from
the watch). The upsert never touches `notified_at`, `reminded_at` or
`dismissed`, so a date slip does not re-announce and a dismissal survives. One
digest lists rows never announced and already-announced rows due within seven
days; the stamps are written when any of the library's targets accepted
it, or when the library has no targets. When every target refused, nothing
is stamped and the next run sends again. Rows dated more than 60 days ago are pruned. The
stamp and `release_radar_last_summary` are written whenever the pass returns,
including after a refused token, so a bad token costs one call a day.
Migration 51 writes `feature.release_radar = '0'` on upgrade wherever
`feature.hardcover` is `'0'`. `SHELF_DISABLE_RELEASE_RADAR` keeps the loop
from starting. Neither table is in the portable archive (G147): a restore
from an archive starts with no watches.

## Self-hosted library sync

Audiobookshelf, **RomM** (digital games), **Komga** (digital comics and
manga) and **Kavita** (ebooks) are the same shape of integration: a server the user runs themselves,
holding digital copies of things Shelf catalogues physically. Audiobookshelf and
Kavita poll; **RomM and Komga sync only when asked**, so
neither adds a task to the lifespan. Credentials go in `settings` encrypted like
every other secret; `services/server_settings.py` reads and writes the rows of the last three.

All four call their server directly rather than through
`services/outbound.py`, and that is the rule rather than an oversight: outbound
pacing exists to be a good citizen on *shared public* metadata and cover hosts.
A server the user owns is theirs to rate-limit, and pacing it would only slow
their own sync. Their cover downloads, and a reader's finished listens from
Audiobookshelf, do go through `outbound.fetch_capped`, but only for its size
limit: they make one attempt, and a host with no interval in
`HOST_RATE_LIMITS` is not paced.

**A saved credential goes only to the address saved beside it.**
`services/stored_credential.py` answers two questions for the four library
integrations and, for saves, the OpenAI-compatible Photo Intake card as a
fifth. That card has no connection test. A test
with no typed credential may use the stored one only when no address was sent
or it is the stored server; otherwise no request is made. A save that would
point a kept credential at another server is refused and writes nothing. The
same server means the same scheme, host, port, path, user info and query
(`url_origin.same_server`). For Audiobookshelf a test compares with the address
in use, `ABS_URL` included, and a save compares with the saved row, because that
row applies again once the variable is removed. The form can show `ABS_URL`, so
saving it back unchanged is not refused: the other fields are saved and the
address row stays as it was. A token that comes only from `ABS_TOKEN` does not
block a save, because the page cannot change it, and it follows the new address
at the next sync. **A reader's own Audiobookshelf key is the second use of
`abs_url`**, under the same rule: `user_settings.abs_key_for` returns the key
only when `may_use_stored` accepts the address in use against the reader's
`abs_token_url`. An admin who changes the address therefore disconnects every
reader until each enters a key again, but no row is deleted, so putting the old
address back reconnects them. The server's `abs_token` never stands in for a
reader's key. For the OpenAI-compatible card a blank address is
`vision.DEFAULT_OPENAI_BASE_URL`, so the route substitutes it on both sides of
the comparison; for the other four a blank means "off". A refused save writes
nothing and redirects back with a message asking for the key again. A RomM cover is fetched with the token, so its URL must have
the configured server's origin: scheme, host and port.

**A refresh never erases.** The four syncs share one rule for an item they
already know: a value the server sends is written (by Kavita only when it is new, below), a value it does not send
leaves the column alone, and a cover is downloaded only when the item has none.
For Audiobookshelf an empty string counts as not sent. The servers give no
usable sign that a cover changed, and a wrong guess would destroy a chosen one.
The one deliberate erasure is an ASIN that an old Audiobookshelf sync stored in
`isbn`. Because a kept ISBN can meet a format change, the Audiobookshelf sync
checks the ISBN the row *will hold* against its `UNIQUE(household_id, isbn,
media_type)` twins, not only the ISBN it received, and skips the item on a
match. The same format change can meet `UNIQUE(household_id, upc, media_type)`,
so for a linked item it also looks for another live item with that item's stored
`upc` under the new format, and skips on a match. A holder in Trash is refused
by the update funnel instead (see *Writing items*).

**Provider identity lives in a side table whose primary key is the provider's
own id** (Kavita is the exception, below) — `romm_records(romm_id, item_id, platform_id)` and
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

### Kavita

`services/kavita_client.py` talks to the server and maps its answers,
`kavita_records.py` decides which item a book is and writes it, `kavita_sync.py`
holds the settings and the run, and `routers/kavita.py` the server-admin routes.
One Kavita *chapter* is one book.

- **The key goes in the `x-api-key` header**, never in the address, where a log
  would keep it, and no redirect is followed: httpx removes only
  `Authorization` when it goes to another host. Errors are raised `from None`,
  because the text of an httpx error can hold a header.
- **The number of a book is not stable.** Kavita gives a new `chapter_id` when the
  title or the series in the file changes and when the file moves to another
  library, and a Kavita that was set up again uses the same numbers for other
  books. So `kavita_records` has a key of its own, `chapter_id` is only unique and
  may be NULL, and a book is looked up in this order: the number, if the path, the
  hash or the title still agrees; a record whose number Kavita no longer shows,
  by path or by a hash that is unique in the run (small PDFs share theirs); the
  ISBN; the title and author, when exactly one eBook fits and no ISBN, volume or
  series position speaks against it; else a new item.
- **`sent` holds what Kavita sent last**, and a column is written only when the new
  value differs from it. So an edit made in Shelf stays until Kavita has something new. With
  `adopted` set (the item was there before, or two items were merged), and for a
  book with several files, whose title Kavita takes from any of them, only an empty
  column is filled.
- **Read first, then write.** Every chosen library is read before the first write,
  so a book that moved between libraries is one book, and a server that stops
  answering changes nothing. Each book is one transaction that holds the write
  lock from before its first read. `kavita_sync._lock` lets one run in at a time.
- **`missing_since`** marks a book that a library no longer shows, only when that
  library was read to its end, and never when it suddenly shows no book at all: a
  right taken away in Kavita looks the same. The item stays; it has no link.
- **A library that is gone from Kavita's list** is named in the result, and in the log
  of the job, as is one that shows no book. Kavita gives no reason. The name comes
  from `kavita_library_names`, which each sync writes.
- **`kavita_last_run`** holds the time of the last run, its error and the time of the
  last good one, for the card. `kavita_last_sync` cannot serve: saving a key sets it.
- **`link_pending`** marks a new item until `audiobookshelf.auto_link` has linked
  it to its other formats, so a sync that was cut off leaves the rest to the next
  one, and a link that a person removed is never made again.
- **The schedule** has no row until somebody chooses, and then means daily. Every
  sync that ends stamps `kavita_last_sync`; saving the first key stamps it too, so
  that there is a day to choose the libraries.
- The Komga and the Kavita card share `static/js/server-card.js`.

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

**Whatever Shelf shows a person in answer to something they did, a screen reader
hears once.** `static/js/announce.js` holds two hidden live regions, one polite and
one assertive, and `shelfAnnounce(text, urgent)`, which adds each message to one of
them as a new element. Errors interrupt; successes, warnings and information wait.
There are four ways in:

- `showToast` announces every toast, and nothing else may write to
  `#toast-container`. A renewed toast is said again, at most once a second.
- A message that a script fills or shows carries `data-announce="error"` or
  `"status"`. One observer speaks it when it appears or its text is written.
- A message in HTML from the server carries `role="alert"` and no mark. The browser
  announces an alert that is put into the page itself.
- A few direct calls, for a sentence that is not on the page in one piece: the Store
  Mode verdict and its number of titles, the camera overlay, the answer to a scan card,
  the unsent scans, the number of items a Browse search or filter found or of items
  selected, and the scan mode when the page opens in another one than Add.

A save that opens another page says so there. The answer, a redirect or `HX-Redirect`,
carries the message in a cookie of 20 seconds (`app/next_page.py`). `app.js` on the next
page deletes the cookie and shows the toast, so a reload or Back says nothing. The item
edit form, the Settings cards, the locations, Delete on the item page and a refused role use
it. A sender that keeps its page after a refusal deletes the message unread. Sign-in, sign-out
and a switch of library or reader delete a message that no page has shown yet.

A modal `<dialog>` makes the rest of the page inert, and a live region there is
silent, so the regions move into the open dialog and back. What a page holds when it
has loaded is not announced, and nothing is said in the first half second. While more
scans wait, a scan card is announced as its status and title only. Store Mode, setup
and join load the file without `app.js`; the sign-in page loads neither. A refused
sign-in, setup or join is a new page, whose alert is often not spoken, so the field that
gets the focus there names the reason in `aria-describedby`.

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
registration scope and the URLs in the manifest file are relative to the
manifest, so both are correct at any prefix. The manifest's `id` is the
exception: it resolves against the origin, so a fixed value in the file would be
wrong under a prefix. A route in `app/main.py`, registered above the static
mounts, serves `/static/manifest.webmanifest` as the file plus
`id: <base path>/store`. **Never change that `id`.** An app installed before the
`id` existed is known by its old `start_url`, which is the same address, so any
other value makes the browser treat Shelf as a different app. The worker's `activate` deletes only its own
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
except on a pull-request build, where a stale `.mo` is only reported. It also
refuses, everywhere, text that nothing marks (`scripts/i18n_text.py`): bare
sentences in templates and in script messages, and media types printed without
`_()`. The `.po`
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

**The light and the dark theme are one list of colours**, `--shelf-*` in
`static/css/input.css`. Each line holds the light value and the dark one, and two
switches, `--light` and `--dark`, drop one of them. The Tailwind names
(`text-shelf-muted`, `bg-shelf-card`) point at the list, and so do the chart
colours in `app/services/charts.py`. The class on `<html>` sets the switches:
`light`, `dark`, or `auto`, which follows `prefers-color-scheme`. The server
writes that class, so the first paint is right with no script, and on `auto` an
open page follows the device at once. It comes from the signed-in person's
`user_settings.theme`, which `app/auth.py` reads in the same statement as the
account; no row, or any other value, is `auto`. A page without a sign-in, a share
link included, has no user in its context and is `auto`.
`fragments/theme_color.html` gives the browser bar the same colour. `dark` on an
element inside a page gives that part the dark colours back: the camera result
and the yellow Wishlist badge. The wrap-up image, the printed labels and the
valuation report have fixed colours of their own. `make check-colours` refuses
any other colour that ignores the theme, and `tests/test_theme.py` measures the
contrast of the list.

**Closing a camera covers one that is still starting.** The browser may answer
long after the reader pressed Cancel, so the scanner engine and Photo Intake's
`static/js/intake-capture.js` keep the same contract:

- `stop()` cancels a start in flight. A stream that arrives for it is ended and
  never shown.
- Each start owns only its own stream. A cancelled one never touches the stream,
  the picture or the result of a newer one. Two starts with no stop between them
  share one request.
- A cancelled start is not a failure: its promise resolves `false`, a live one
  resolves `true`, and only a start that is still wanted rejects. So a page's
  `catch` is always about the camera it is showing.
- No barcode is reported after a stop. ZXing's `resume()` opens the camera again,
  so it is a start and follows the same rules. If the browser refuses it, Scan and
  Shelf Fill close the viewfinder and say so.
- Leaving the page (`pagehide`) is a stop.

A page that waits before it starts the scanner (Scan, Shelf Fill and the edit
page) checks after each wait that the camera is still the one it opened.
html5-qrcode opens the camera itself and offers no way in, so there a cancelled
start may light the camera for a moment before it is ended. The wanted aspect
ratio goes into the camera request, because the library would otherwise apply it to
a stream it has not handed over, and leave the camera on if that failed.

**A click- or submit-triggered htmx control is guarded by default.** A
delegated listener in `static/js/app.js` marks the control that issued a
request `aria-busy` (a spinner in CSS) and disables it — a form's submitter,
not the whole form — until `htmx:afterRequest`, which fires on success,
error, abort and timeout alike. It never disables a text input (a
search-as-you-type box is only marked), never re-enables a control it did
not disable, and ignores a request a form listener cancelled, which gets no
`afterRequest`. What it disabled is keyed on the request's `xhr`, not the
element, because htmx rewrites `detail.elt` between events. It works
alongside `hx-disabled-elt` rather than deferring to it. A control carrying
`data-busy-keep-enabled` is marked busy but never disabled. Repeatable
controls such as the rating control's star buttons use it, because a disabled
button drops focus and htmx then has nothing to restore it to after the
`outerHTML` swap. **Mark missing** and **Mark all missing** in an audit's report use
it too: a second press is harmless, because a mark keeps its first date. The submit buttons of the Scan and Shelf Fill barcode forms use
it for another reason: a disabled one would swallow the Enter of the next scan
(the scan queue, below). So a new htmx
button needs no attribute to be guarded, and an Alpine control can opt into
the same look with `:aria-busy`. The 2px bar at the top of the viewport
remains for requests no control started (lazy loaders, polling,
`htmx.ajax`).

**Disabling a button drops its keyboard focus to the page body, so the guard
gives it back after a failure.** All four must hold: the button had focus
when the request began (read before it is disabled); the request failed, read
from the response status and not from `detail.successful`, which htmx leaves
unset when a listener cancels the swap (a status of 0 is a lost reply, a
timeout or an abort, and a 4xx or 5xx also counts); focus is on the page body
now, so a user who moved it elsewhere keeps it there; and the button is still
on the page and not disabled. Focus returns without scrolling, and it shows a
ring only for a keyboard user, because the browser decides that. A success is
left alone: the swap or the handler decides where focus goes. **The Scan and
Shelf Fill barcode forms are the exception.** Their buttons are never disabled,
and the scan queue puts focus in the barcode field when a scan is submitted,
because a barcode scanner types into whatever has focus. The same happens when the
answer to a scan card is sent: a pick, the five digits, **Restore**, **Add
copy** or a magazine's **Add confirmed issue**. It also happens when anything but the barcode form itself sends a change
whose reply goes into the page's results list: **Add** on a title search result,
**Add by hand**, and **Look up again** in a Shelf Fill session. The barcode form is
left out because a scan that had to wait goes out later, when the user may be in
another field. Such a request also selects what is in the barcode field, so that a
scan replaces a half-typed code, but not if the field already had the focus: somebody
may be typing there. The answer to a card never selects it, for the same reason. None
of this scrolls the page. After a camera scan, or while the camera
is open, the barcode field does not get the focus, because that would open a phone's
keyboard; the next typed scan ends that. A request from elsewhere then only takes the
focus off the form that sent it, so a phone's keyboard closes and a scanner's next
code is not typed behind the title. Nothing
moves focus when a card comes back: the next code may be half typed, or the user
may be in another field. If no card comes back for the five digits, their field
gets the focus again with the digits selected, unless the user has moved on or
made another scan. After any other failed answer the focus stays in the barcode
field: on a button or in the manual form the next code would be lost. A failed
request into the results list never gives the focus to a card, because the five
digits waiting there belong to another book. The two
other things that may move the focus are the first key of a scan, described next, and
a card with `autofocus`, by the rule after that.

**Any other button needs no focus rule, because the first key of a scan finds the
barcode field.** A `keydown` listener in `static/js/scan-queue.js` moves the focus to
the field, without scrolling, and selects what is there, when a letter or digit is
typed where nothing takes text. It does not cancel the key, so the browser puts that
same character into the field. The stars keep their focus for a keyboard user, and a
phone's keyboard stays closed. The listener leaves the key alone when:

- the focus is in a text field, a text area, a `<select>` or anything editable;
- Ctrl, Meta or Alt is held, an input method is composing, or another listener has
  cancelled the key;
- a `<dialog>` or the shortcut help is open;
- the key is a lower-case `s` or `b`, the shortcuts for Scan and Browse. Generated
  copy labels start with a capital `SHF-`.

A `<select>` uses letters and digits itself, to jump to an option. So one that belongs
to the barcode form gives up the focus after a change made with the pointer, and the
next scan is caught. Shelf Fill's pickers stand outside the form and belong to it by
`form="…"`, so the listener is on `document`. A change made with the keyboard leaves
the focus, because each arrow key is a change and the user may still be choosing.

**An answer may take the focus only if the user has not moved on since the
request was sent.** htmx focuses the first `[autofocus]` in what it swaps in,
whatever the user is doing. A listener in `static/js/app.js` applies the rule to
every htmx answer, so a fragment only marks its control and needs nothing else:

- At `htmx:beforeSend` it remembers which element has the focus, and its text.
- At `htmx:beforeSwap` the user has moved on if another element has the focus, or
  if the same field holds other text. The page body and an empty field do not
  count.
- At `htmx:afterSwap` it then takes `autofocus` off what was swapped in,
  out-of-band parts included. Another answer's part that has not settled yet
  keeps its own.

The state is kept by the request's `xhr`, so with two requests out each answer is
judged by its own. There are two special cases. A queued scan (below) is sent
after its field was emptied, perhaps with the next code half typed already, so
any text in the barcode field counts as moving on, even if it was there when the
request went out. The same holds for the answer to a scan card and for **Look up
again**, which can also bring a card that asks for five digits. And if the answer replaced the element the user had moved to,
nobody has the focus after the swap, so the new control still gets it. The
decision is made at the swap because htmx may put the focus back on a new element
with the old id before it settles, 20 ms later, and the two cases then look the
same. Typing in those 20 ms also counts as moving on, or a scanner's code would be
cut in two. A user who only moves the focus in those 20 ms can still lose it.

**A client-side queue owns sending on Scan and Shelf Fill.**
`static/js/scan-queue.js` serves each `form[data-scan-queue]`. It stops the
user's submit before htmx sees it, copies the form's values, empties the field,
and sends the copies one at a time, in order, because each Shelf Fill scan takes
the next position on the shelf. A scan goes out in a new task (`setTimeout`), never
inside the user's own submit event, because Firefox drops a submit triggered there. The
request is still the form's own htmx request,
with the copied values put in place at `htmx:configRequest`, so the swap, the
toast, the sound and the Shelf Fill request key work as for any other. The queue
advances on the XHR's `loadend`, not on `htmx:afterRequest`: htmx still holds the
form's request at that event, so a submit made there would wait in htmx's own
queue. A scan is answered when a 2xx reply holds a scan card; any other is listed
as not sent until the user sends it again or discards it. Unanswered scans are
mirrored to `sessionStorage`, keyed by library, user, reader and form URL. After
a load they are listed and never sent on their own. The camera path does not use
the queue. The five-digit field of an older book's card feeds the queue as well:
eight characters or more there are the next scan, with the page's settings of that
moment, and the card goes on waiting. The rule is length, not typing speed.

Two flags in the queue follow the session. Each shows its own block above the
buttons, and at most one is true:

- `signedOut`, after the 401 with `HX-Redirect`: the line with the **Sign in**
  link.
- `elsewhere`, after the 409 with `HX-Refresh`: the page was opened for another
  person or library, and what to do about it.

A refused queued scan sets its flag and stops the queue: the scans behind it join
the list unsent, because each would be refused too. Send again sends without
asking first, since the server refuses what does not belong to it. Two events on
`document` set the flags for requests outside the queue, such as a camera scan or
a pick: `shelf:signed-out` and `shelf:drawn-for-another`. The first counts only
while the list is in memory only, the second only while there are scans to lose.
The message for the second also advises a reload, but only when the page has no
scan to lose. If the refused request was an htmx one other than the current scan, the block is
scrolled into view when it is outside the window or under the top bar. The same
happens when the refused scan, or one waiting behind it, came from the five-digit
field of a card, which can be far below the list, but only while the barcode field or
nothing has the focus: somebody typing elsewhere must not lose sight of it. A refused scan from the barcode
field scrolls nothing. The focus stays.

A lost connection changes neither flag. Any other answer to a queued scan clears
both, but only if the scan went out after the last refusal on the page
(`refusals` counts them): an older one says nothing about the session now. A
return from the browser's page cache clears them too.

When the browser refuses `sessionStorage`, the list exists only in the page. The
queue then marks its form `data-scan-queue-memory-only` while a scan is unsent.
With the mark, every sign-in link on the page opens a new tab, and `app.js`
refuses the 401 with `HX-Redirect` for every htmx request on the page, such as a
title search or a change of shelf, not only for a scan or an Add. `checkReadingAs()` does
not reload the page either. The 409 with `HX-Refresh` needs no mark: `app.js`
never follows it, on any page. A new card's cover check
(`data-cover-pending`) never follows the 401 either, wherever the list is. A timer
sends it, so the page would leave in the middle of the next code. While the list is
stored it is stopped without a message, and the next scan gets a 401 of its own.
Both are refused at `htmx:beforeOnLoad` by a
listener on the element that sent the request, because a swap may have taken that
element off the page, and its events then never reach `<body>`.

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

**The wrap-up's closer look never reaches the image.** The page has a second
part, *A closer look* (`fragments/wrapup_closer_look.html`): facts about the
signed-in reader's own period. `wrapups.closer_look` builds it from
`finishes` (re-reads, stops, ratings, page counts, books per month),
`reading_goals.card` (a year only) and `journal.in_period`, and returns `None`
when every fact is empty. It shows beside the empty-period box too, where there
is no canvas. The route reads it in the same `BEGIN` snapshot as the counts and
the tiles, so they agree. It asks for the `journal` feature's state before it
opens that connection, and draws the month chart itself
(`charts.column_chart`). The image is made to be sent to other people, and the
section holds ratings, stopped reads and private quotes. **The invariant:** the
script reads `#wrapup-data` and every `[data-wrapup-tile]` in the document, so
the section stays outside `#wrapup-data` and nothing in it carries a
`data-wrapup-*` attribute. Two tests hold it:
`test_nothing_in_the_section_can_reach_the_image`
(`tests/test_wrapup_closer_look.py`) checks the markup, and
`test_wrapup_closer_look_leaves_the_image_unchanged`
(`tests/e2e/test_wrapup.py`) compares the downloaded PNG byte for byte before
and after a rating, a quote, a stop and a goal.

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
UI; the rest derives. Its `prefix` or `label` is also the control's name for a screen
reader (`filter_label()`). The templates' `hx-include` lists come from a
`filter_includes()` Jinja global; **both** routes that render the filters —
`/api/search` in `app/routers/items.py` and the `/browse` page load in
`app/routers/pages.py` — read their values with
`values_from(request.query_params)`, build their WHERE with `build_where`, and
declare no filter parameters of their own; and `browse.js` reads the same
declaration out of a `type="application/json"` block. A parameter that
widens the scope rather than narrowing the set is a **rider**
(`browse_filters.RIDERS`, today only `all_libraries`): every control's
`hx-include` carries it, and nothing else in the registry sees it (see
*Households → The sanctioned exceptions*).

A filter can also **widen another filter**. `include_sublocations` has no
condition of its own: it names `location_filter` in `widens`, and `build_where`
then uses that filter's `widened` condition in place of its `condition`. Unlike
a rider it is in the address, in saved searches and in the API. The places below
a location are found through `parent_id`, never by path text
(`locations.SUBTREE_SQL`). The query uses `UNION`, not `UNION ALL`, so it ends
on a parent cycle in a restored file.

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

The Status filter has one value that is not a stored status: `unread`
(`config.UNREAD`), no status or `want_to_read`. Its rule is `reading.UNREAD_SQL`,
which the trip list's suggestions use too. The filter adds
`browse_filters.HAS_STATUS_SQL`, the types that carry a status; the trip list
has its own, narrower list of types. Its word is `StatusLabels.unread`, which only
`filter_options()` yields: a form reads `options()`, so none can offer it. Its
count comes from the same grouped query as the other choices and overlaps the
one of `want_to_read`.

Every dropdown's counts are **cross-filtered** — a dropdown's count group is
the where-clause with its own filter removed, via
`build_where(values, exclude=...)`, so the number beside an option says what
selecting it would yield. Both routes get them from one helper,
`browse_counts.filter_counts`, which is what stops the page load and the first
HTMX swap disagreeing (issue #37: `/browse` used to count globally, so the
numbers changed the moment any filter was touched). With
`include_sublocations` on, each location's count takes in the places below it.
`copies_here` is the number of copies at the chosen place, shown when it differs
from the number of items. Only `/api/search` sets
`render_oob_counts`, so only its fragment emits the out-of-band copies of the
`<select>`s — the initial page render must not, or the ids would duplicate.

Every value in the load-more querystring is percent-encoded, in
`browse_filters.querystring`, with no per-filter switch. An unquoted `&`, `#`
or `+` in a search would cut or change what page two asks for, and a new
filter cannot forget to quote.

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

The reply to a search also replaces the filter `<select>`s, so a late one could
put back a choice the reader has since changed. Every control that searches
carries `hx-sync="#item-grid:replace"`, so its search cancels one still in
flight from any control, itself included. The sync is on the grid because the reply replaces the
controls, and a request queued on a replaced control is lost. The grid element
itself stays. The load-more markers carry no `hx-sync`, so a scroll never cancels
a search. Searches that `browse.js` starts with `htmx.ajax` (a restored filter
set, a reset) belong to no control. For those, `dropLateReplies` swaps only the
reply to the newest request for the results.

A third invariant completes it: **an active filter always keeps its control and
its value**, on the page and in the swap. Every later request is built from the
controls, so a filter whose control is missing, or whose `<select>` has no
option for the value, would drop out at the next change and widen the list
without a word. So a select that depends on the library (Tag, Language) or on a
feature (Lent out, Digitization) also renders while its filter is active, and a value with no
option gets a selected one of its own. A location or author that is gone
carries `data-gone`, and its chip then shows the sentence without the filter's
prefix. `browse_counts.filter_counts` compares Location and Players the way the
SQL does, as integers, and the page compares Tag without case. The session
replay in `browse.js` (`restoreFilters`) follows the same rule: a stored value
this page has no control or option for is loaded as a full page, so the server
draws it. The one exception is a type key in `media_types_filter` that the page
does not list: the server refuses an unknown key with a `422`, so the replay
drops that whole list. The stored set carries the library it was made in, and a
page drawn for another library discards it.

**A saved search is one stored querystring** (`saved_searches.query`). The Save
form sends the live filter controls through `filter_includes(riders=False)`, and
the server reads them with the registry and writes
`browse_filters.querystring(values)`, so nothing the client invents is stored.
Opening one is a plain link, `/browse?<query>`, and no result is stored.
**`sort` is always written, the default included**: `restoreSort()` applies the
device's last sort to an address that names none. `app/services/saved_searches.py`
is the only reader and writer of the table (`tests/test_item_write.py` pins the
writer) and holds the limits: 60 characters for a name, 50 searches per user and
library, 2,000 characters for a query. The routes
(`app/routers/saved_searches.py`, viewer) take `BEGIN IMMEDIATE`, re-check the
user (the actor, so a guardian reading as a managed reader saves their own),
then compare the library the panel was drawn for with the active one. The
reader's membership is read again under the same lock, and a reader who was
removed gets the same answer as a mismatch. A mismatch writes nothing and answers with a reload link and no form. A search
that is missing, deleted, another user's or another library's gets one answer.
Every refusal is a `200` that renders the panel, because htmx swaps no 4xx.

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
store page and the library's owned and wishlisted items live in the browser;
unknown books queue locally and flush via `/api/store/queue`. **An unknown
product barcode is only checked.** `barcodeClass` in `store.js` decides by the
digits what a code is, after the list had no answer: a book, a product, a
magazine (977, which names no issue, so it gets no verdict) or a misread.
`joinsQueue` is the one place that says which of them the queue takes.

`GET /api/store/data` sends every owned or wishlisted row, also one with no code
(`codes: []`), for the title search, which runs on the device. `kind` is a ready
label (a film's disc format, a game's platform, else the type; absent for a plain
book). `barcodes: true` tells the page that the list has more than ISBNs: one
that an older `store.js` stored has no such key, and then a disc gets no verdict
in place of a wrong "not in library". On the device the list is stored in a
shorter form (`packData`: rows, and no code that another one implies). Measured
with 35,000 made-up items: 4.5 MB as answered, 2.5 million characters as stored,
of about 5 million that a browser allows. The answer keeps the shape an older
`store.js` can read, because the worker can run that one on the first load after
an upgrade. A script from before 0.171.0 would also still queue a disc, or have some
waiting. The flush looks such a barcode up among the items, under the same write
lock as for an ISBN, and files nothing when none holds it: it names the code in
`unknown`, beside `results`, and repeats in `trashed` those that an item in Trash
holds. The list itself carries such barcodes in `trashed` too, for whoever may add
(`trash.lone_barcodes`), so a disc in Trash gets the same answer before and after a
reload. A scan of one asks for the list again each time, because the item may have been
restored since; without an answer the stored list decides. `store.js` takes them off the queue and names them on the page until the person
dismisses the line or scans something new. They are kept in
`shelf-store-not-saved:<user>`, which a sign-out leaves alone, as it does the queue. An
older script does not know the key, so it keeps them in its queue, sends no second
request in that flush, and the newer script clears them on its first sync.

**Price links are addresses, never prices.** `price_links` in the same answer is
`price_links.for_store`: `[{"name", "url"}]` with `{barcode}` or `{title}` still in
the address. The eBay host comes from a fixed list; a custom link goes along when
`{barcode}` is its only placeholder. `store.js` encodes the value, drops a link it
has no value for, and draws plain links (`renderPriceLinks`). The server contacts
no shop, and the service worker does not touch a request to another origin.

**The dataset and the queue are per library.** The
page carries the identity it was rendered for (`data-household-id`,
`data-user-id`); the dataset lives under `shelf-store-data:<household>:<user>`,
and every other `shelf-store-data*` key is removed on load, so a switch of
library or user never reads another's titles. The dataset's `elsewhere`
list (the other libraries' owned codes, above) is stored apart, under
`shelf-store-elsewhere:<household>:<user>`, and swept on load the same way.
It is written after the own dataset and, if that write fails for storage,
removed alone: an offline reload then shows no "Also in" note rather than
a stale one, and the own dataset is kept. It is also removed to make room when
the own dataset or the scan queue cannot be stored. If the queue still cannot be,
it lives in memory, the page says so, and each later queue write tries storage
again. The note names those libraries
on a `NOT IN LIBRARY` verdict only; the scan is still queued. A queue entry is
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

The worker also handles `/start`, the manifest's `start_url`. The navigation goes
to the network; when that fails, the worker answers with a redirect to `/store`,
which its Store branch serves from the cache. Nothing about `/start` is ever
cached. Only the Store page registers the worker, refreshes the dataset and
flushes the queue, so a launch that opens another page does none of the three.

**Sign-out clears the device's copy of the library.** `static/js/signed-out.js`
removes every `shelf-store-data*` and `shelf-store-elsewhere*` key and deletes
the `/store` page from each `shelf-store-*` cache. It keeps
`shelf-store-queue` (unsent scans exist nowhere else), the display preferences,
and the worker's static files, which are filled only at install and hold no
library data. Two pages load it: `/login?signed_out=1`, where the sign-out
redirects, and the "Signed out of Shelf" notice under proxy sign-in. On the
first, the script then replaces the history entry with plain `/login`, also when
the cleanup failed. Otherwise Back to that page after the next sign-in would
clear the new list. A plain visit to `/login` must not load it, because an
expired session lands there too and would wipe the offline list from a phone in
a shop. The next online visit to `/store` fills both again.

**The worker's scope is the whole app, so a page outside Store must not load a
file from an address the worker caches.** After an upgrade the previous
release's worker stays in control until the new one has installed. It answers
every address in its own list from its own cache, so a new page would get the
old release's files. `static/` is therefore mounted twice. Store loads its
shell from `/static/…`, the addresses the worker holds offline. Every other
page loads the stylesheet and scripts it shares with Store from
`/static/live/…`: the same files, at an address no worker lists.
`/static/live` is mounted first, because Starlette takes the first mount that
matches. One case remains: Store's own first load after an upgrade can still
pair the new page with the old files, because its offline copy has to stay on
the cached addresses.

### Numbers and JSON a request sends

SQLite holds a signed 64-bit integer, and binding a wider one raises. So a
number is checked before the handler uses it:

- **A path, form or query parameter** takes a type from `app/row_ids.py`:
  `RowId`, `FormInt`, `QueryInt`, `StoredInt` (inside a union or a list) or
  `FiniteFloat`. Out of range is a `404` for a path id and a `422` for the
  others. A census in `tests/test_row_ids.py` fails for a parameter with no
  limits.
- **Text that a route turns into a number itself** goes through
  `app/numbers.py`: `whole` for a whole number between two limits, `amount` for
  a finite number, zero or more. Both answer `None` and never raise, and the
  caller keeps its own message.
- **A JSON body read by hand** goes through `json_object` in
  `app/json_body.py`. It answers `None` for anything that is not an object,
  a body nested too deep to parse included, and the route refuses with a `400`.

### Item routers

The item routes are five modules sharing the `/api` prefix: `items.py` (scan,
CRUD, search, bulk operations), `items_covers.py` (status polling, retry,
manual search and selection, upload, removal), `items_covers_bulk.py` (the
bulk cover retry), `items_csv.py`
(export, and the import's request: the upload, the row loop and the summary;
each row's work — `import_row`, its savepoint `row_savepoint` and the
per-import location cache `RowLocations` — lives in
`services/csv_import.py`) and `items_catalog.py` (search-a-provider-then-add for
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
`services/item_merge.py` holds the merge: `merge_into` merges one pair and
`copy_cover` runs once after the last, while the route in `items.py` keeps the
request, the transaction and the wording of a refusal. Split on 2026-09-07, when
two independent changes together pushed the module past the cap.
`items_film_scan.py` is a third of this shape: the film tail of the UPC scan,
moved out of `items_common.py` at that module's own size cap. It declares no
router; `/api/dvds/add` and `/api/shelf-fill/film-pick` call its `pick_film`.
`items_book_scan.py` and `items_game_scan.py` hold the same tail for a book and a game.

- **Every `items` column has a declared merge rule, and the kept item mirrors
  its primary copy.** `item_merge.MERGE_RULES` names each column's rule: fill
  when empty, join (notes), fill as a group (`Group`: digitization, series,
  Audiobookshelf, Hardcover, cover), a rule of its own (`visibility`, `owned`,
  `location_id`), per-reader, or kept. `tests/test_item_merge.py` fails on a
  column with none. `MERGE_FILLABLE` and `MERGE_GROUPS` are derived from it.
  `_settle_location` sets `items.location_id` to the primary copy's after the
  copies move; before they move, `_seed_first_copy` gives an owned, located
  item that never had a copy row its first copy, so its shelf is not lost. It
  reads the `owned` each record had before the pair was merged, so an unowned
  record's shelf does not become a copy.
- **A copy nobody recorded is asked for, never inferred.** An owned record with
  no copy and no location may be a second object or the same one entered twice.
  `asks_own_each` says when that is open, for the box on the Duplicates page and
  for the route alike. With `own_each: true` the route calls `give_each_a_copy`
  before the first pair, so the new copies are moved and numbered like the rest.
  One without a location stays secondary until `settle_primary`, after the last
  pair, so that it cannot blank the item's location.
  Anything but a JSON `true` means no. A file (`owned_objects`) never gets one.
- **An identifier is copied only if its slot is free.** An ISBN or UPC a third
  live item holds is left out. One a trashed row holds, or an ISBN that is not
  valid, refuses the merge before that pair writes anything, and the route
  rolls back the pairs before it.
- **The cover file is copied, not shared,** to the kept item's own
  `<id>.jpg`. `copy_cover` runs last because it commits. A cover that cannot be
  read or stored never fails the merge.

`reparent_children` moves every child record of the merged-away row onto the
kept one before the `DELETE`, because each child table is `ON DELETE CASCADE`.
List membership moves through `lists.reparent`, which lives in the module that
owns `list_items` rather than beside the other reparent helpers, and carries
one rule the others do not: an **owned** keeper sheds the wishlist membership
it just inherited, since owning a thing and wanting it cannot both be true.
`borrowings.reparent` moves the loans. The merge route refuses two records that are
both borrowed, since an item has at most one open loan, and a borrowed record with a
copy of its own beside an owned one (`hides_borrowed_copy`): no column says which copy is the borrowed one.
`borrow_requests` move too, pending and decided: one requester pending on
both rows would collide on the pending key, so `UPDATE OR IGNORE` keeps the
kept row's and the leftover is deleted, the `_reparent_tags` way.
Gift claims move through `gifts.reparent`, so that `app/services/gifts.py`
stays the one module naming `wishlist_claims`: `UPDATE OR IGNORE` moves the
merged-away item's claim, and when the keeper already holds one the other's
claim is left to the cascade (`UNIQUE (item_id)`, one claim per item).
Up Next rows move through `up_next.reparent`, after the reading states are
folded, because it reads the folded status (see *Households → Personal state*).
The packing-list row moves through `trip.reparent`.
`romm_records`, `komga_records` and `kavita_records` move too (`_reparent_server_records`): the server
still holds that file, and a sync that finds no record for it would make the
merged-away item again. The kept item keeps its own details:
a moved Kavita record only fills what is empty (`adopted`), and a moved Komga or
RomM record is marked `merged` and writes nothing. It counts as *unchanged* in the
sync. Only a merge sets the mark, so a record that came to its item by its ISBN, such
as that of a book with a new id in Komga, goes on updating it. One moved record is not
marked: when the kept item has no record of its own and the same server made both items
with the same title, series, number and platform (`_made_from_one_file`). That is an
item from an archive import, which holds no records, and it would else never be updated
again.
The `music_*` tables are deliberately left to the cascade — each keys a single item
by design.

Each media family that needed its own page got its own router rather than more
of `items.py`: `music.py`, `periodicals.py`, `shelf_fill.py`,
`location_order.py`, and `romm.py` / `komga.py` / `kavita.py` for the three sync integrations.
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
missing cover, never a value already on the item. It chooses the empty fields
under the write lock, so a value saved during the lookup counts. A game with no
BGG id is found by its title, so a new title during the lookup drops the match.

**Jigsaw puzzles** (`puzzle`, #339) have no metadata source. The piece count is
the one new column, `items.piece_count`; a type with a single number of its own
does not earn a side table, as a board game's players do not. `services/puzzles.py`
holds its limits, the ranges of Browse's **Pieces** filter and the reading of a
count out of a product name; the write funnel applies the limits on every path. The
brand is `publisher`, under another label (`config.publisher_label`). A scan with
the type picked goes to `items_puzzle_scan.py` before detection, asks UPC Item DB
for the name, and files through `items_film_scan.file_film` like a disc, or
answers with the add-by-hand card. Auto never picks the type. `covers.NO_COVER_SOURCE`
keeps the cover search from asking the book providers about a puzzle.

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

**Disc formats live on the film, as one column.** `items.disc_format`
(migration 132) is NULL for unspecified, or a comma-joined set of `dvd`,
`bluray` and `uhd`, always in that order. `services/disc_format.py` is the one
owner: the keys and labels, the parser, the reader of a barcode's title and the
Browse condition. `validate_item_fields()` runs its `parse` on every write, so
only the canonical form is stored. It is a column and not a child table because
nothing needs a value per disc, and a combo pack stays one row in every count.

- **The value is dormant on any other type.** Changing a film's type keeps it,
  as with `platform`, unless the edit form never showed it (`services/edit_form.py`). The item page, the Browse filter, the Duplicates page and
  API v1 read it on `dvd` items only, so it is neither shown nor counted until
  the type changes back.
- **A scan takes it from the raw retail title, and only when it files the
  film.** `scan_film` (`items_film_scan.py`) calls `from_title` before the title
  is cleaned, because cleaning strips the format tags. A bare "4K" is the
  transfer, not a disc, unless `+`, `/`, `&` or `,` joins it to "Blu-ray", in
  either order. The type hint is one
  choice for every disc, and "Blu-ray" on a console is a feature, so neither
  counts. The insert alone writes it: a duplicate, a promoted wishlist film and
  a restored one keep what they have.
- **The choice card carries it in a hidden field.** The pick is a second
  request and has only the cleaned title. Both pick routes
  (`/api/dvds/add`, `/api/shelf-fill/film-pick`) accept it, and drop an unknown
  value instead of refusing a pick over a field nobody saw.
- **Bulk edit writes films only.** `items_common.bulk_set_disc_format` takes
  the field alone (any other key in the request refuses it, supported or not),
  picks the `dvd` rows of the selection under the write lock,
  and reports that number.
- **A file writes it only where the edition is clear.** A DVD and a Blu-ray of
  one film share title and director, and the CSV has no barcode. So a CSV row
  that matched by title while another item has the same title and author
  (`twins` in `csv_import.update_from_row`, from the pairing) writes no format, not even into an
  empty one. The archive does carry the barcode, and `disc_format.withheld`
  names the columns a record must not write on the row it matched. A record
  replaces a stored format only on a shared ISBN or UPC. A title match may only
  fill an empty one, and only when no other item of the household, live or
  trashed, has the same title and authors with no ISBN (`Library.same_title`).
  `archive_match.withhold_doubtful`, the last step of `_record_preflight`, drops
  the columns. When the two UPCs differ (in
  their 13-digit form), or a title match refuses a format that differs from the
  film's, the film takes neither the format nor the UPC. Writing
  the UPC would make the next run of the same archive match on it and replace
  the format.

**Digitization is two columns on the item, with one owner.**
`items.digitization` (migration 133) is NULL for not done, or `done`, `verified`
or `skipped`. `items.digitization_note` (migration 134) is free text of at most
500 characters, kept whatever the state, because "disc 2 missing" is a reason
for an item not being done. `services/digitization.py` owns the states and their
words, the types that take one (`dvd` and the physical music types), both
parsers and the Browse condition, as pure functions. `validate_item_fields()`
runs the parsers on every write. The form and the filter say `todo` for NULL;
it is never stored, and a file may not hold it. The state belongs to the item
and not to a copy, so the condition joins nothing and an item with two copies
counts once.

- **The values are dormant on an item that takes no state.** `takes` is true for
  an owned item of those types only. Selling the item or changing its type
  clears nothing. The item page, Browse and API v1 then neither show nor count
  it, and both write routes leave it alone. The Duplicates page is the
  exception: it tests the type but neither ownership nor the feature flag,
  because a merge moves the values either way.
- **Only a person, an import or a merge writes them.** No scan, sync or provider
  does. They are shared facts, not personal state, and writing them touches no
  status or read.
- **Two routes write from the UI** (`app/routers/digitization.py`, both editor
  then feature). `POST /api/digitization/items/{item_id}` always sets the state,
  and the note only when the form carries one: the one-tap button sends none, so
  it cannot clear it, and an empty field does. `POST /api/digitization/bulk`
  writes the state and never a note, on the rows of the selection that take one,
  and reports how many it left. Both read the rows through `items_live` under
  `BEGIN IMMEDIATE`.
- **A merge and the archive treat the two as a pair**, so one release's note
  never lands beside another's state. A merge copies them only when the kept row
  has neither (the `digitization` group in `item_merge.MERGE_RULES`). An archive record that may write them
  writes both, a missing half as NULL; one with neither changes nothing.
- **An archive record writes them only where the release is clear.**
  `digitization.withheld` shares `disc_format.release_match` with the disc
  format rule. A shared ISBN or UPC lets a record replace the pair. A title
  match may only fill a row that has neither half, and only when no other item
  has that title, the two UPCs do not differ and the disc format rule did not
  refuse the UPC. A refused pair refuses the UPC too, or the next run of the
  same archive would match on it and replace the pair.
- **A CSV row applies each column on its own**, and a blank cell is no opinion,
  so a state with a blank note keeps the stored note. A row whose title matches
  more than one item (`twins`) writes neither.

### Writing items

Every path that creates an item — scan, manual add, CSV import, photo intake,
Hardcover sync and discover, Audiobookshelf, Komga, Kavita and RomM sync, the store's
offline queue, music and periodical adds, the game/DVD/book adds, archive
import — goes through `insert_item()` in `app/services/item_write.py`. It reads the column set from
the live table rather than carrying its own copy, raises on an unknown field
instead of dropping it, and leaves unset columns to their `SCHEMA` defaults.
Callers pass their own connection so the insert and any follow-up writes share
one transaction. It is also where the physical-copy projection happens: a write
that carries `location_id` calls `item_copies.sync_primary_location()` on the
same connection, so every add and edit surface keeps an item's primary copy in
step without any of them knowing copies exist. That call creates a first copy
only for an owned item, and an update that turns a located item owned creates it
then (see *`items.location_id` is the compatibility seam* above).

When the library already holds the item, there is nothing to insert. What
happens to the holder is one rule, `answer_holder()` in
`app/services/item_add.py` (see **What an add does to a holder** below).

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
configured game platform; a `disc_format` must parse, and is stored in its
canonical form; a `digitization` state must be one of its three keys, and its
note at most 500 characters; `reading_status` is one of `want_to_read`,
`reading`, `paused`, `dnf`, `read`; `owned` is 0 or 1. A field an update does not carry is not
validated, so touching `notes` never reads `isbn`; `rating` is an integer
from 1 to 10 (`rating.validate`). The five personal columns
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

**A series has tags and a default location, and a book that joins it gets them.**
`services/series_defaults.py` owns `series_tags` and the rule. A book *joins*
when a write leaves it in a series and `series_names.key` of its series was
another before; there is no live inheritance after that. The rule sits in the
three write funnels of `item_write`: `joining()` reads which rows are outside the
series before the `UPDATE` (G217), and `joined()` tags them after it, on the same
connection (G118). The rename of a series, a raw `UPDATE`, calls the same
functions. A writer says who it is with `joins=`: `AUTO`, the default, leaves out
what `item_tags_removed` holds for that book; `BY_HAND` (the edit form, bulk **Set
series**, a rename onto a series with tags) gives every tag; `NOT_A_JOIN` (the
archive import, a duplicate merge) gives none. A row restored from Trash does not
join, and with the Series feature off nothing is given. `tags.detach_tags` is the
one place that records a removal. `gc_orphaned_series_meta` also drops the tags
of a series that no item is in, and `tags.gc_orphans` keeps a tag that a series
uses. `routers/series_tags.py` has the four routes of the series page.

The default location is `series_meta.default_location_id` (`ON DELETE SET NULL`),
written by `store_default_location` in `routers/series.py`. `joined()` ends in
`give_location()`: a live, owned book with no location on itself or on a live copy
gets it, through `update_item_fields`, which makes the first copy (G96). An item
that turns from unowned to owned gets it by the same rule (`bought()`, called by
`item_write._copy_what_became_owned`). It is left
out when the update names `location_id` itself, for e-books and digital music, for a
row whose `source` is `audiobookshelf`, `komga`, `kavita` or `romm`, and for every write of
those four (`joins=SYNC`), because a file on a shelf would get a physical copy. `NOT_A_JOIN` leaves it out too,
also for a copy that comes back after it had left. A wish gets none until it is
bought. A rename settles in three steps: `renaming()`
before the items move, `joined()` after, and only then does the target take over what
the source alone had, so that no book is touched by it. The archive carries the
default as `default_location`, a path; preview and import both keep such a location
out of the ones only items name (`locations_to_import`).

**Add-time defaults ride the insert funnel's transaction.** Two
`ContextVar` blocks carry what the Scan card sets for a session:
`tags_svc.default_tags(raw)` and `item_write.default_reading_status(raw)`. An
add route wraps its insert in them, and `insert_item` applies them to the row
it inserts or restores, on the same connection, so the item and its defaults
commit together or not at all (G118). Only a row the funnel files takes them —
a `duplicate`, `promoted` or `in_trash` result never reaches the funnel, and
neither does a holder that `answer_holder` restores. Each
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
  overwrites what the user left. It records no dates. The funnel's hook still
  records a read for it (an undated `finished` read for `read`), as for any
  status write.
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
refused **before anything is written**, so the archive import's preview can
name the refusal before apply (`GOTCHAS.md` G85). The archive import also runs
each record in a savepoint, which rolls back a record that raises after its
insert anyway (**Each archive record imports whole or not at all**, under
*Data*), and the CSV import does the same for each row (**Each CSV row
imports whole or not at all**). Ownership is judged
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
> *Not in library* offline and a flush adds it to the wishlist; an owned
> add promotes a wishlisted row to owned under the same `BEGIN IMMEDIATE`
> as the guard read, as described next.

**What an add does to a holder.** Finding the item that already holds the
place stays with each route, because the keys differ: ISBN, barcode, title and
platform, release id, issue number. What happens to it is one rule.
`item_add.answer_holder(db, item_id, owned=…, location_id=…)` applies it and
returns an `Answer`: `outcome` is `restored`, `promoted` or `duplicate`, and
`bought` says that a wished-for item became owned. The book, game and DVD
title adds, the music release add, the music scan, both magazine guards and
photo intake call it. The other scan guards, Add by hand and the board game add
look only at live rows and call `item_write.promote_wishlisted` directly, which
is the same rule for a live holder; a trashed one reaches `insert_item`.

- **In Trash:** restored. An owned add also makes an unowned row owned.
- **Live and wishlisted, on an owned add:** promoted (card status `promoted`).
- **Anything else is left alone**, a *neither* row included. An owned item
  never moves.
- **The chosen shelf goes with the purchase**, in one write with `owned`, so
  the first copy is made once and in the right place. It beats the shelf noted
  on the wish. With no shelf chosen, or one deleted meanwhile, the noted shelf
  stands. `location_id` has no default, so a new caller cannot forget it. An
  import passes `insert_item(shelf_is_chosen=False)`: a file's location is not
  a shelf someone just chose. An open Shelf Fill claim runs last, so the
  session's shelf wins.

The caller holds `BEGIN IMMEDIATE`, taken before the read that found the
holder, and logs, renders and calls providers after its block has closed.

**A doubtful match writes nothing**, because marking the wrong item owned is
worse than a duplicate card. A game or DVD matched by title is answered only
when `item_add.years_agree` accepts the two years; a missing year contradicts
nothing. Photo intake answers a match on a printed ISBN, or the item that
`intake._title_holder` finds. A printed ISBN buys a book wish only when the row's title fits it
(`titles_agree`, and neither `record_names_another_volume` nor
`another_of_the_series`): a misread digit can give the valid ISBN of another volume. These pass a
title without a subtitle, so when only the row's title goes on ("Dune: House Atreides" or
"Dune (House Atreides)" for the wish "Dune", `title_match.only_first_goes_on`), the wish is not bought if the authors differ. Nor
is it if the wish is named like its series, unless both name the same volume.
`intake._isbn_holder` compares all of this, so every look by ISBN gets the same answer. It reads
the row's own authors, never a looked-up one: that lookup used the doubted ISBN and would name
the wish's author. When they do not fit, the row is treated as one without an ISBN: an
item found by title answers it, and otherwise it goes back to the user (`to_check`)
with nothing written. A looked-up ISBN is not compared here, because the lookup has
checked its title. For a book type `_title_holder` finds an item with the row's
title and one author in common, compared by `authors.matches`. When the row or
the item has no author the title alone finds it, but buys it only when no other
item of that type has the title. Among items that share an author an owned one
is answered first, then the one with the same author text, so a wish is not
bought beside an owned copy. Other types need the same author text, because a
film's year and a game's platform are not on the row. An authorless book row
whose title is held under another ISBN than the printed one may be another
book, so it goes on to the lookup, and the question is asked again with the
author found. That author finds the item but buys only under the title-alone
rule, and it does not rule out an item that the row's title alone finds. An ISBN from its title search counts only when the row's authors were
read and `titles_match_exactly` accepts the title found. Otherwise it neither buys a wish nor,
through `restore_trashed=False`, restores an item from Trash. A printed ISBN's holder is
answered before a title's, at both checks, and a title's holder stored under
another valid ISBN is another edition, so the row is skipped and the wish stays.

**A merged MusicBrainz release is looked up by the id that came back.**
MusicBrainz can answer a merged release with the one that replaced it. The
music add therefore looks for the holder of the returned id, after the lookup
and under the lock, and the artwork is fetched by that id. A refresh re-reads
its item and release under the lock and answers 409, changing nothing, when
another item holds the returned id. That holder may be in another household or
in Trash, so the sentence names nobody.

**When a route decides on a `SELECT`, the transaction is the third.** Every
add path that reads a duplicate guard and then inserts on the answer runs both
inside one `BEGIN IMMEDIATE` transaction, taken as the first statement of the
block — photo intake's confirm, the UPC scan flow, the game, DVD, music release
and Hardcover adds, the magazine confirm, the borrower delete. A guard that may
promote its holder takes the lock too, even where the insert is in a later
block, as in the book title add and the magazine scan. `get_db()` hands back
sqlite3's deferred isolation,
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
decides nothing about the insert** — photo intake and the UPC scan both query
before their provider calls, to skip a paced request on a row already held, and
the locked re-check below is what decides. Photo intake re-checks on both of its
paths: a book found by its printed ISBN is asked for again under the title in
the photo, and then under the catalogue's title, which is the one stored. That
last question ignores an item under another ISBN, a title with other numbers and
a title that lacks the photo's `": subtitle"`,
because `titles_agree` also accepts a bare series title for one of its books. It
refuses two different subtitles inside the titles, and a volume number behind the
colon that the other title contradicts. It reads the catalogue's title only, so
`title_match.record_names_another_volume` also reads the volume in the catalogue's
separate subtitle field. The words there are not compared: *Outliers* with another
subtitle is still the book in the photo. When Hardcover filled in what the first
catalogue lacked, `_lookup_metadata` returns its title and subtitle in `hc_ids`, and
its volume is checked the same way. Its words are not: they may be a translation.
`_save_item(db=…)` then inserts in the same transaction. An `IntegrityError` is
classified only after that transaction has rolled back; inside it, the row's own
partial write would look like a rival's. Each pre-check runs in its own short
lock, because it may promote the holder it finds, and closes it before the first
request; holding the write lock across that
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
error arm, the edit form's refusal (the words are in
`fragments/item_edit_refusal.html`, keyed on the code; htmx gets that fragment alone
with a 200, and a form sent without htmx is redirected to the edit page with
`?error=<code>`), a `{"ok": false, "message": …}` body, a
per-row `errors` line on CSV import. Two provider-backed boundaries also
check the ISBN digit and the location *before* their lookup (`/api/scan`'s
add mode, `/api/books/add`), so a mistyped value never costs a network call;
lookup modes compare a code that fails the check only as it was scanned, so an
old row that holds the same text is still found, and a computed digit never
names a book nobody scanned.

**An ISBN is looked for in every form a row may hold.** New rows store the
ISBN-13, but an old one can hold the ISBN-10, or a text with hyphens or spaces,
and the unique key takes that for another book. `services/isbn_holder.py` answers
for both: `stored_forms` lists the texts this household holds a valid ISBN under,
in Trash too, and `live_item` names the live item of one media type, the one
stored under the ISBN-13 first. The adds (`/api/scan`, `/api/books/add`, manual
add), Photo Intake, Store Mode, the barcode resolver, Import library and the
Audiobookshelf sync's look for a new book all use it.
Both functions run on the caller's connection, so they are safe under its write
lock, and they never rewrite the stored text. `stored_forms` reads the whole ISBN
index, about 2 ms for 20,000 items. The archive import therefore builds its own
map once (`archive_match.old_isbn_forms`), and keeps the library's ISBN text when
it updates such an item. White space round the ISBN-13 is cleaned then, unless an item
in Trash holds the clean one. Import library and `POST /api/hardcover/add-to-shelf` ask for the whole book
family and not for one type (`_find_by_isbn` in `routers/hardcover.py`): a `book` comes
first, then the ISBN-13, then the oldest item. CSV import and the Komga sync do not look for the old
forms.

**A user's value is refused; a provider's is dropped.** The funnel is strict
in both cases. A value typed into a form, a CSV row, or the store queue is
refused with its message. The one exception is a CSV row's ISBN: `import_row`
checks it with `canonical_isbn_pair()` first, and a refused one is dropped while
the row imports. The row then matches by barcode if its normalizer gave one, and
otherwise by title and author, against items with no ISBN or with the same text
(`csv_pairs`). The response lists each row that lost its ISBN in
`isbn_dropped` (the first 20, with the true count in `isbn_dropped_count`). A
skipped row, or one whose item already holds the text, is not listed. A finish date
that is left out is listed the same way, in `date_dropped`. An ISBN
that arrives from a provider — an Audiobookshelf record, a Hardcover edition,
an Open Library title-search hit,
a row in a portable archive — is pre-cleaned at the call site with
`canonical_isbn_pair()` and dropped when it fails, with a warning in the log
(and, for an archive, a line in the import's error report, unless the matched
item already holds the same text), because a sync or a
restore that refuses a whole row over a bad ISBN loses data. A new row is stored
without one; an Audiobookshelf refresh keeps the ISBN the row has. The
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
  claim. An old row can be stored under the ISBN-10 of the same book, so that
  form is looked for as well, after the ISBN-13 and before the barcode, and only
  while no live row holds the ISBN-13. No unique key guards that check, so
  `insert_item` takes the write lock before it when its caller has not. By default — a **person** re-adding something — it restores that row
  and returns its id, applying the caller's ownership intent only toward owned
  and leaving every other stored field alone. The one addition is the chosen
  shelf, which a row takes when it turns from unowned to owned. With `restore_trashed=False` —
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
join, so they restore at that guard, through `answer_holder`, before a redirect
(music) or a card's link (periodicals) to a page that would bounce to Browse. CSV import's dedup reads find an existing row directly — no
`INSERT` to fold into — and restore it there, as they do the item the title
pairing gave a row. The portable archive import
classifies every record before it writes anything (`_classify` in
`services/archive_match.py`, shared by the plan and apply stages): a live record
whose twin is in Trash gets a **`restore`** verdict, found by its own physical
lookup over ISBN and UPC, and by the title pairing — the funnel keys on ISBN and UPC
only, so an ISBN-less record would otherwise land as a second live row beside
its trashed twin. And the external-id matchers of
the five syncs (Audiobookshelf's `abs_id`, Komga's, Kavita's and RomM's record tables,
Hardcover's `hardcover_book_id`) read the physical relation so a trashed twin
is *seen* and skipped, counted as `in_trash`: through the view, an ISBN-less
item would miss and be duplicated, and a Komga or RomM record would be hidden,
tripping its table's primary key on the re-insert and rolling the whole sync
block back.

**Live wins wherever the key is not unique.** The funnel's own lookups need no
ordering — a trashed row holding a unique slot means there is no live holder.
Its ISBN-10 look is the exception, and asks for a live holder of the ISBN-13 first.
But the Audible import's ASIN (`csv_import.match_audiobook`),
`find_duplicate_issue`, `abs_id`
and `hardcover_book_id` are covered by no unique index, so each lets a live row win
and acts on a trashed hit only when no live row matches. Without that, deleting
one of two equal matches and re-importing resurrects the deleted one. A title
match is the exception: with several items of one title, the details decide, and a
live item wins a tie (`title_pairs`).

**`deleted_at` is written by exactly four functions** — `item_write.trash_item`
/ `restore_item` and `item_copies.trash_copy` / `restore_copy` — and both
funnels refuse it as a caller-supplied field name, so it cannot be reached
through `update_item_fields` either. A source pin in `tests/test_item_write.py`
holds the four-function claim by enclosing function, not by file. `left_on` has
the same rule and its own pin, with three writers: `depart_copy`,
`edit_departure` and `return_copy`. Four routes
put rows into Trash — the item delete (`routers/items.delete_item`, also what
Browse's bulk delete loops over), Remove copy (`routers/item_copies`), the
Audiobookshelf excluded- and remapped-library cleanup (`routers/sync`, which
visits every household) and CSV import, for a
row its file marks `deleted` (the row body, `services/csv_import.py`) — and
`tests/test_trash_funnel.py` pins exactly those four, scanning
`services/csv_import.py` along with the routers. The archive import is the
fifth caller, from `services/archive_apply.py`: a record in its source's Trash is
created and then trashed with the source's own date, which is what
`trash_item`'s and `trash_copy`'s optional `at` exists for (validated first: a
malformed or future date means "now"). Carrying `deleted_at` is also why the
archive's `FORMAT_VERSION` became 2 — an older reader refuses the archive
rather than importing its Trash as live rows; a version 1 archive imports every
row live. `FORMAT_VERSION` is now 3, for the same reason (see
**The portable archive is versioned** under *Data*). **No import ever
trashes a row that was live before it ran.** An archive record that matches a
live item is skipped or updated by the import's mode, whatever its file says. A
CSV row marked `deleted` that matches one is skipped in both modes; any other
CSV row that matches one is skipped or updated by mode. None of them touches
`scan_log`: the link survives, recent scans join `items_live`, and a restore
re-links it for free.

**`DELETE FROM items` lives in exactly three functions** —
`item_merge.merge_into` (the husk, after `reparent_children` has moved every
child, including trashed and departed copies), `_retire_kids_book` (`database.py`, a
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
context. `copy_locator.context` reads the live pair, real parent IDs
(`locations.ancestors`, at most 32 nodes) and at most three direct copies on either side in one explicit
read transaction. It never substitutes the primary copy/item location or uses
a caller-supplied location hint. Missing/trashed/departed/mismatched pairs get the same
404; missing/cyclic/deep hierarchy and null/tied/missing positions stay explicit.
The SQL window matches Arrange's display order and bounds returned rows, not
database work. Nothing writes, repairs order, clears a mark or calls a provider;
recorded location/order is not proof of physical presence. Links are ordinary
native navigation and work without JavaScript.

The mirror of the write funnel: **every read of `items` in `app/` goes through
the `items_live` view, and every read of `item_copies` goes through
`copies_live`** — never the physical table. A copy read there is not trashed
**and still here**. Both views are also scoped to the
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
  reads (`services/csv_import.py` — ISBN, UPC for a row with no valid ISBN, ASIN,
  and the item the title pairing gave the row, by id) —
  the existing-item scan and import paths must still *see* a soft-deleted row,
  so that a restore can match on it rather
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
- the five sync external-id matchers — `services/audiobookshelf.py`,
  `services/komga_records.py`, `services/kavita_records.py`, `services/romm_records.py`,
  `routers/hardcover.py` — which must *see* a trashed twin in order to leave
  it alone (see *Writing items* above);
- the Trash service (`services/trash.py`) — the expired count and the ids Empty
  expired purges, `copy_state` (which tells `restore_copy`'s three `None`
  outcomes apart), `purge_item`'s guard and the Trash page's listing. Trash is
  the one surface whose whole job is the rows the views hide;
- the two portable exports, which carry Trash: the archive's item read
  (`services/archive_export.py`) and the CSV export's editor/admin branch
  (`routers/items_csv.py` — a viewer's export stays on `items_live`, because
  the Trash page is editor-only);
- the import pairing's one read of the household's items
  (`services/import_pairs.read_library`), because an item in Trash can be the one a
  row means, and counts as another item of its title;
- the archive import's trashed-twin lookup (`services/archive_match.py`, ISBN in
  either form and UPC, and the paired item by id) and its pre-import `MAX(id)` bound, one
  statement text read by both the plan and apply stages
  (`services/archive_plan.py`, `services/archive_apply.py`). The bound is physical
  so a trashed row numbered above the live maximum is still inside it.

On the **copies** side (`COPIES_ALLOWLIST` in the same script) **most entries are one class: a
read that exists to predict a UNIQUE violation reads the physical table,
because the constraint does.** A trashed or departed row still occupies its unique slot, so
a guard asking "will this insert collide?" must see such rows or it predicts
*no collision* and hands the collision to SQLite. `item_copies` carries three
such rules, and each has its mirroring reads:

| rule | reads that stay physical |
|---|---|
| `UNIQUE(item_id, copy_number)` | `sync_primary_location` and `add_copy`'s `MAX` half (`services/item_copies.py`); `_reparent_copies` (`services/item_merge.py`) |
| `copy_barcode UNIQUE` | `_barcode_conflict` (`routers/item_copies.py`); the archive import's clash read (`services/archive_apply.py`) |
| the literal `copy_number = 1` in the backfill | `backfill_legacy_locations` (`services/item_copies.py`), plus migration 26, its append-only twin |

Two consequences are easy to get wrong. **A join is part of the read**:
`_barcode_conflict` is `FROM item_copies c JOIN items i`, both physical, because
an inner join to `items_live` would hide a trashed *item's* copy just as
effectively as reading the view would. And **one statement can carry both
classes** — `add_copy` reads the highest `copy_number` (predicts the constraint)
and whether the item has any copy at all (an ordinary read) and is therefore
split in two, the `MAX` on `item_copies` and the `COUNT(*)` on `copies_live`.

**The rest are a different class, and say so at their entries**, because
a reader who generalises the rule above would "fix" them by repointing them at
the view. All read the physical table to find a row the view deliberately
hides, and none predicts a constraint: `restore_copy` and `purge_copy`
(`services/item_copies.py`), which have to start from the trashed copy they act
on; `return_copy`, `departed_for_item` and `departed_copy` (same file), which
find the copies that left; the four Trash service reads above that join copies; the archive export's
`_copies_by_item` (`services/archive_export.py`), which carries trashed and departed copies into the
archive; `_seed_first_copy` (`services/item_merge.py`), which asks whether an
item has a copy row of any kind, since a trashed or departed copy also means
its shelf was recorded and a merge must not invent another; and `_reparent_copies`' row-selection read
(`services/item_merge.py`), which moves a merged item's trashed and departed copies onto the
keeper — through the view they would stay parented to the husk and be destroyed
by its `ON DELETE CASCADE`, losing a restorable row, or the only record of a
departure, for good.

The partial unique index `idx_item_copies_one_primary` needs no exemption,
because `trash_copy` demotes a copy in the same statement that stamps it
(`tests/test_trash_funnel.py::TestTheGeminiN1Contract` pins it), and so does
`depart_copy`. That is what
lets `add_copy` decide primary from a `copies_live` census unchanged: without
the demote, trashing an item's only primary copy and adding another would
collide with the trashed row still holding the slot. The three primary-lookup
reads that go through the view depend on the same contract.

**Every entry also carries its item visibility decision** (row 14d): one
`[visibility: …]` comment line above its key, from a closed set. `predicate`
means the read applies `household.visible_sql`. `caller-guarded` means a viewer
reaches it only after a view read has answered. `sees-all, gated` means a
member, owner or server-admin gate stands in front, and those see private rows
anyway. `sees-all, probe` means it predicts a UNIQUE violation or finds the row
a view hides, so it must see every row. `n/a, boot` means no request is in
scope. `tests/test_visibility_allowlist.py` fails an entry with no tag, two
tags or an unknown one, and a `predicate` entry whose file never calls
`visible_sql`. A new entry needs its tag; a viewer-reachable read fits only
the first two.

A stale allowlist entry fails the suite, exactly as the write funnel's does, and
so does one whose declared hit count drifts from what the code produces.

## Testing

Two suites, and they **cannot share one pytest invocation**: the unit and
integration tests run in-process against a temp data directory, while the E2E
tests drive a real browser against a uvicorn subprocess that the fixtures boot
themselves. `make test` runs the first, `make test-e2e` the second.

**The release gate makes no live third-party call.** That is a stated
invariant, not an accident of which tests happen to be written. The E2E suite
enforces it for every host: `_boot_server` (`tests/e2e/conftest.py`) sets the
standard proxy variables to the local stub in its *fixed* environment block, with
`127.0.0.1` and `localhost` exempt. The stub refuses a request for any other host
and records the host, and an autouse fixture fails the test that caused it. A
test that means to ask names the hosts with `@pytest.mark.refuses(...)`; the call
is still refused, and a named host that was not asked fails too. The proxy
variables cannot reach three calls: the cover from a typed address
(`services/manual_cover.py`), which has a transport of its own, the Hungarian
library's `yaz-client` process (`services/oszk.py`), and the container's health
check (`app/healthcheck.py`), which asks only 127.0.0.1 and which no browser test
server loads. `tests/test_outbound_blind_spots.py` reads every module in `app/`
and pins that there is no fourth.

The unit suite has a guard of its own, `tests/offline.py`. A Python audit hook refuses every
connection, datagram and name lookup to an address other than the loopback, from any thread,
and the teardown fails the test that caused it, also when the app swallowed the error. It
replaces nothing, so a test's own transport or local server works. It does not see a child
process.

The stub also answers for the providers that tests do use. For UPC Item DB,
`tests/e2e/conftest.py::upc_stub` is a session-scoped
stdlib HTTP server that replays responses recorded under `tests/fixtures/`, and
`_boot_server` injects its URL into the *fixed* environment block every E2E
server gets — so no test opts in, and an inherited `SHELF_UPC_LOOKUP_URL` from
the developer's shell cannot displace it. The stub host is deliberately absent
from `HOST_RATE_LIMITS`. The same stub fronts the ISSN portal: `_boot_server`
  also points `SHELF_ISSN_PORTAL_URL` (`config.issn_portal_url()`, read at call
time) at it. `SHELF_CROSSREF_JOURNAL_URL` is also in that fixed block: the
Portal miss asks the same local stub for Crossref, not the live provider.
`SHELF_MUSICBRAINZ_URL` and `SHELF_COVERART_URL` are in that block too, so a
music scan in E2E asks the stub rather than MusicBrainz or Cover Art Archive.
Both serial paths answer404, so a977 scan in E2E degrades to the manual-title
card rather than reaching either provider. Dedicated tests use synthetic local
journal envelopes for success and verify dispatch under a URL prefix too.
`SHELF_TMDB_URL` is in that block as well, and the stub answers TMDb's film
search and movie-details paths, and its TV search, series and season paths
(`/search/tv`, `/tv/{id}`, `/tv/{id}/season/{n}`; one invented series whose
every body's `id` or `season_number` matches its path, per the identity
invariant), from recorded fixtures with invented titles and no posters. An
unknown search query answers an empty result page. No shared E2E server has a TMDb key (`TMDB_API_KEY` is cleared from
the inherited environment), so every other DVD scan stays credential-gated;
`tests/e2e/test_scan_film.py` boots its own server with a key to drive the
film scan, a season box's scan and the title search's **Seasons** panel
against the stub. IGDB needs no equivalent: it is credential-gated
and skips cleanly when no credentials are configured.
`SHELF_HARDCOVER_URL` (`config.hardcover_api_url()`, read at call time) is in
that block as well: the same stub answers `/hardcover/graphql` from a small
in-memory library (`_hardcover_answer`) and records each request, so a saved
token's pushes and syncs in E2E land on the stub, never on Hardcover. Pacing
is keyed on the URL's host, so the stub is unpaced.
`SHELF_UPDATE_CHECK_URL` (`config.update_check_url()`) is in that block too. The
stub answers the update check with version 999.0.0 and two before it, but no server asks until a
test turns the check on or presses **Check now**.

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
sliding JWTs, per-IP rate limiting (per-token on `/api/v1`, per-network on sign-in, per-row on paced reads) with `Retry-After` on every `429` and the wait in the error frame of a refused stream, encrypted secrets,
write-only credential fields, allow-listed image hosts for cover downloads,
`noindex` + unguessable tokens on share links and invite links, per-library
roles checked against the membership on every request, and an item visibility
rule read into every connection's scope, so viewers, share links and API
tokens never read a private item ([Item visibility](#item-visibility)), and
a gift-claim view that no owner or member of the library can read (*The
claim-secrecy invariant*, under Households).

**A stored credential goes only to its stored address, and an exported CSV cell
is never a formula.** The first rule covers the Audiobookshelf, Komga, Kavita and RomM
tests and saves, the OpenAI-compatible Photo Intake save, and RomM covers; see
[Self-hosted library sync](#self-hosted-library-sync). For the second,
`services/csv_cells.py` puts a `'` in front of a text cell that starts with
`=`, `+`, `-`, `@`, a tab or a carriage return, after any leading quotes, and
the import of Shelf's own format removes one. A plain number is left alone.
Counting the leading quotes is what makes the pair reversible.

**Keys from Open Library are checked before they join a URL.** Only a full
match of `/works/OL…W` or `/authors/OL…A` is fetched; any other key reads as no
such record.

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
Hardcover token and the personal Audiobookshelf key on the same page follow the
same write-only rule and are never returned or logged. The Audiobookshelf key
is sent in one request, `GET /api/me`, with no redirect followed. That reply
holds the account's own token, so it is never logged, and only the username
and the account id from it are rendered.

**Covers are private to signed-in users, and to their household.** `/covers/`
needs a session, so the sequential `<item id>.jpg` names enumerate nothing for
an anonymous caller, and neither does a `preview_<isbn13>.jpg` left by an
unsaved scan. `/covers/{name}` is a route, not a static mount
(`app/routers/cover_files.py`): `<id>.jpg` is served only when the item is the
requester's household's and its stored `cover_path` names that file, after a
real-path check that the file sits inside the covers directory. The lookup
reads the physical items table with the household predicate rather than
`items_live`, because the Trash page shows trashed items' covers. It also
takes `household.visible_sql`, so a viewer who knows a
[private item's](#item-visibility) file name gets the same 404 as for another
library's cover. The route
serves through the static handler's `file_response`, so it keeps the ETag
and answers `If-None-Match` with 304; a plain file response would re-send every
cover on every Browse page. A preview is served to any session, whatever its
library: it is not yet any library's item. A share
visitor reaches only the link's own scope, through
`/share/{token}/cover/{id}`: the route looks the item up in `items_live` under
the link's scope, serves the file the row names (never a path built from the
URL), and answers every miss — out of scope, in Trash, private, no cover,
unknown, revoked or expired token, Sharing off — with the unknown-token bytes. Its
connection opens inside `public_scope()`, so `items_live` hides a private
item whoever is signed in on that browser. It is exempt from
the share limiter because a page holds up to 500 covers; the 128-bit token is
the defence. A capability-name scheme (unguessable file names, no session)
was rejected: it needs a schema change and an on-disk rename migration, and it
leaves a leaked URL working until its token rotates. An API token reads covers
through `/api/v1/items/{id}/cover`, which looks the item up in `items_live`
(so a private item is a 404 there too) and serves only what
`covers.cover_file` validates; the bearer is never read on
`/covers/` itself.

**A portable archive never crosses between libraries.** Every export and
every import upload is written to its own `mkstemp` file (mode 0600, random
name), and a staged import preview is bound to the library and user that made
it, checked on both reads; a mismatch is refused as expired. A stray file is
swept after 6 hours by the next archive request. See **Archive requests are
isolated from each other** under [Data](#data).

**The URL sub-path is configuration, never request data.** `SHELF_BASE_PATH`
is read once at startup and refused unless it is built from `A–Z a–z 0–9 . _
~ - /` with no empty, `.` or `..` segment, because it is written into HTML
attributes, Alpine expressions, script strings and response headers, and that
alphabet cannot break out of any of them. A prefix taken from a header such as
`X-Forwarded-Prefix` would hand that lever to anyone who can reach the
container. The session and CSRF cookies are scoped to the prefix, and logout
also clears a pair left at `/` from before the setting was turned on.

**The address on a printed label is configuration too.** A location label's QR
code holds a full address, and a printed one cannot be corrected. So Shelf does
not use the request's host: someone printing from `localhost` or through a
tunnel would print labels that no other device can open. A server admin saves
the origin in Settings → Library → **Public address**
(`POST /api/settings/public-address`, the `public_address` row in `settings`).
`app/services/public_address.py` accepts `http` or `https`, a host and an
optional port, at most 100 characters, and checks the stored value again on
every read. `location_url` adds `SHELF_BASE_PATH` and `/location/<id>`. The
browser suggests its own origin in an empty field, and nothing is stored until
the admin saves. LAN addresses are accepted, and for `localhost` or a loopback
address the sheet warns that other devices cannot open it. Share and invite
links do not use this setting: the page builds them from the browser's own
origin.

**Proxy sign-in trusts an address, so the address must be the proxy's
alone.** With `SHELF_TRUSTED_PROXY_AUTH` on, any request from an address in
`SHELF_TRUST_PROXY` can name any user in the header. That is why the feature
is off by default, refuses `*`, an unset list and any network, never reads
the header on `/api/v1/`, never creates an account, and keeps server admins
out unless `SHELF_PROXY_AUTH_ADMINS` is on. What Shelf cannot check is the
deployment: the proxy must strip the browser's copy of the header, and no
other client may share the proxy's source address (every process on the host
for `127.0.0.1`, a Docker bridge gateway, rootless or Desktop port
forwarding). The public docs say both first. A cookie is still honoured on
`/api/v1/` from every peer, the trusted proxy included, as before. See
[Proxy sign-in](#proxy-sign-in).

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

**A write that names the request's user re-reads that user under the write
lock.** Auth resolves the user at the start of a request. An admin can delete
that account before the route writes, and a write of the id into a column
with `REFERENCES users(id)` would then raise a foreign-key error and answer
500. `app/live_user.py` closes the window: `require_live_user(db, user_id)`
takes `BEGIN IMMEDIATE` when `db` has no open transaction, reads the `users`
row on the caller's own connection, and raises `UserGone` when it is gone.
`get_db()` rolls the transaction back, so nothing is written. `app/main.py`
registers one handler for `UserGone`, which returns
`auth.auth_required_response`: the expired-session answer (htmx: 401 with
`HX-Redirect: /login`; `/api/`: 401; a page: 303 to `/login`). Auth gives an htmx
request without a session the same answer, a stream an error frame, and
everything else a 303, `/api/` included (see **Where a sign-in returns to**). The handler catches
only this exception, never every `IntegrityError`. The module imports
nothing of the app, so `item_write` and the services call it without a
cycle. The writers that call it: share links, invites (create and consume),
checkouts and the scan **Lend** mode, borrow-request create, approve and
decline (cancel answers 404 instead: the requests cascade with the user),
`borrow_requests.decline_pending_for_items` (trash, privacy edits, merge) when
a user is in scope, API tokens, the Account page's saves, reading status, the
personal-state funnel (`item_write._personal_user`, which also covers
`fill_personal_if_unset`), CSV import (checked once at the top of the import
connection), gift claims, the Up Next queue, saved searches, and the Hardcover binding (`hardcover.bind_account`,
`hardcover.ids_still_bound`).
**A stream cannot answer 401 once its `200` is sent.** The Hardcover import
and export streams (`routers/hardcover.py`) therefore catch `UserGone`
themselves and end with one `{"type": "session_ended"}` frame instead of
`done` or `error`; the settings component then sends the page to `/login`.
Both check the reader again before `done`, and the import also before its
cover phase and before each cover write. A per-item failure does not swallow
`UserGone`: it re-raises past the item loop's `except Exception`. The
Audiobookshelf import is not a stream: it re-raises `UserGone` the same way, and
the handler gives the expired-session answer.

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
names the target's scheme, host and port only, and logs the exception's *type* rather
than the exception, whose string form carries the request URL. A vision
provider that cannot be reached is named to the user the same way
(`url_origin.display`), so a `user:pass@` in its address is not shown.

`RedactQueryFilter` stays installed on the `httpx` logger as defence in depth
rather than as the primary control — it strips a URL's userinfo unconditionally
and blanks credential-named query values, so anything that logger does emit is
already clean. Where a provider accepts a credential in a header, Shelf uses one
and stays out of the question entirely: the optional Google Books key travels
only in `X-Goog-Api-Key`, and TMDb v3, which requires its key in the query
string, is the reason the query half of that filter exists at all.
See [SECURITY.md](../SECURITY.md).

**A key that no header can hold is never given to the HTTP library.** `httpx`
refuses a header with a line break and quotes the whole header in its error, so
a traceback would hold the key. `services/sendable.py` says whether a key can be
sent, and if not, why, in a sentence that holds no part of it. `outbound.fetch`
and `fetch_capped` ask it for every client that goes through them and answer
such a request with a 401 of their own, so the client reports a refused key. The
clients that call `httpx` themselves (Audiobookshelf, Hardcover, ISBNdb, Kavita,
Komga, RomM, Photo Intake) ask before they build the header, and every **Test**
button shows the sentence. Settings and the Account page refuse such a key when it
is typed in (`sendable.typed_problem`), and store nothing of that form. Only there a
space inside the key is refused too: a browser makes one of a pasted line break. A key stored
earlier is not judged at a save, so it blocks no other setting. The key forms in
Settings take their htmx attributes and their message from
`fragments/settings/key_form.html`, so a refusal leaves what was typed on the
card. `config.get_setting_value` takes white space off both
ends of a value from the environment.

The last line is `log_handler.quiet_http_errors`, for an error nobody thought of.
It wraps the log record factory, so it covers every logger and handler. In a
traceback it leaves out the text of the `httpx`, `httpcore` and `h11` errors that
quote a header or an address, and of the errors behind them; the frames and the
error's name stay. Every other error keeps its text.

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
