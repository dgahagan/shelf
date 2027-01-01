# Gotchas — traps agents (and humans) keep hitting

Trigger-keyed, curated institutional memory for this codebase. Read by
`/design-plan` (a design that trips a trigger is a design defect),
`/impl-plan` (cite applicable ids in task notes), `/plan-review` (check the
plan addresses matching entries), and `/run-plan` (inject matching entries
into subagent prompts).

**Rules for this file** (curation happens in `/run-plan`'s finish step and
`/plan-review` findings — subagents never write here directly):

- One entry per trap. Stable ids (`G1`, `G2`, …) — never renumber; retired
  entries keep their id with status **retired** or move to the Graveyard.
- Format: trigger heading ("When …"), then **Rule** / **Why** / **Evidence**
  (commit + date) / **Verify** (one concrete, runnable check proving the trap
  still exists — a grep, a test invocation, a short reproduction against a
  scratch copy of the DB — that a future session can run mechanically from
  inside `shelf/` and get a yes/no; command blocks sit at column 0 so
  heredocs copy-paste clean) / **Status** (`documented` |
  `linted: make check-x` | `retired`).
- An entry that cannot state a Verify line is an opinion, not a gotcha —
  sharpen it or don't add it.
- An entry that gains a lint tripwire shrinks to the rule plus the gate — the
  lint is now the memory. An entry whose trap no longer exists gets retired,
  not deleted. An entry whose trap is real but whose lint would be noisy says
  so explicitly (see G39); "Lint candidate" as a standing TODO is not a state
  an entry may sit in.
- Two entries that fire on the *same trigger* are one entry. The file is
  trigger-keyed: splitting one decision across two ids means a reader who hits
  the trigger sees half the answer (G41 → G43).
- A fact that belongs to a procedure lives **in that procedure**, not in a
  parallel copy here. A copy drifts, and the drift is invisible until the two
  contradict each other (G20 → `../CLAUDE.md` §Releasing Shelf).
- Soft cap ~40 active entries: past that, prune, promote to lints, merge by
  trigger, or split by domain.
- This file is **committed** (unlike `.devdocs/`): these are codebase facts that
  help any contributor, and the lint-graduation path needs them in history.
  No personal info, ever (repo is subtree-published).

---

## G1 — When adding columns to a table defined in MIGRATION_TABLES

- **Rule:** Add the column in **both** places — the append-only `ALTER TABLE`
  migration *and* the table's `CREATE TABLE`. `MIGRATION_TABLES` CREATEs run
  after the MIGRATIONS loop, so a fresh DB never sees the ALTERs and an
  upgraded one never sees a CREATE-only column.
- **Status:** linted — `tests/test_schema_parity.py` bootstraps a fresh
  database and fails on any column reachable only through MIGRATIONS.

## G2 — When an Alpine component method continues after an await/fetch

- **Rule:** Never rely on `$el` or `$root` inside an async continuation — they
  are bound at call time, and after the await the component may have
  re-rendered, leaving the node stale or detached. Capture what you need
  before the await.
- **`intake.js` is stricter: no `$el`/`$root` at all**, not even before an
  await and not in a comment — `tests/test_intake.py::
  test_intake_js_has_no_el_or_root_magics` fails on either. Copying
  `manualAddForm`'s `rootEl = this.$el` shape into `intakePage` goes red there;
  give the root an `id` and use `document.getElementById`, as the file already
  does for `intake-video` (#119 T7, `3457291`, 2026-09-26).
- **Status:** linted — `make check-alpine` flags `$el`/`$root` used after an
  `await` in `static/js/`.

## G3 — When code inside a migration (or any write transaction) logs

- **Rule:** Don't emit log records from inside a migration's own write
  transaction. `SQLiteHandler` opens a second connection to write
  `log_entries`, which blocks on the in-flight transaction until SQLite's
  5s busy timeout and then fails.
- **Why:** Five migrations logging in-transaction cost ~25s of startup, five
  tracebacks, and dropped log records on a real pre-0.5.0 DB upgrade.
  Surfaced only in the manual pass on a real database — unit fixtures build
  fresh DBs and never exercised the path.
- **And a G3 violation made through `logger.*` reddens nothing.**
  `SQLiteHandler.emit` wraps its own write in `except Exception:
  self.handleError(record)` (`app/log_handler.py:22-33`), so the busy timeout is
  caught inside the handler and the request completes normally. The cost is five
  seconds and a dropped log record, not a failing test — which is why the trap
  survived in four routes until someone went looking. Measured on
  `feat/issue-83-dupe-guards-under-lock` (2026-09-05): moving
  `hardcover.py`'s `logger.warning` inside the locked block took two tests from
  ~0.5s to **11.21s** and both still passed. **A `_log_scan` inside the block
  behaves differently** — `items_common._log_scan` writes `scan_log` on its own
  connection. Until 0.193.0 it had no `try`, so the test went red after ~6.3s
  (measured the same day, T3's mutation on the game and DVD adds). Since 0.194.0
  it only logs, so it needs a stopwatch too. So when you mutation-check a G3 claim:
  expect red from a bare second connection, and expect a **stopwatch** from
  anything routed through `logging`. If your only pin is "the test still
  passes", you have not checked G3 at all.
- **A line about a database that has just refused a write** must not go into that
  database: it waits a second time, fails, and `handleError` prints a long traceback.
  Log it with `extra=log_handler.CONTAINER_ONLY`. The same for a line that has to be
  written while the lock is held (the archive import's refused records).
- **The lock is released by `rollback()`/`commit()`, not by leaving the
  `with` block** — so on a *refusal* path the rule is **roll back, then log**.
  Moving the log outside the block is the legible form of that and is worth
  doing, but a log emitted after an explicit `db.rollback()` and still inside
  the block is already fast and its record still lands. Knowing which of the
  two edits is load-bearing matters when you mutation-check the fix: reverting
  "log outside the block" while leaving the rollback in place changes nothing
  and looks like a toothless pin, when in fact the pin is fine and the
  mutation was the wrong one. Restore the *original* shape — log inside, no
  rollback before it — or you have not tested the trap.
- **Evidence:** `7f4c645` (2026-08-18, found in the 0.5.0 manual pass).
  The logging-is-silent half: `af6b7a7` and `6def115` (2026-09-05, issue #83).
  Fourth instance, and the one that says the trap is not only a migration
  problem: `1ee23b9` (2026-09-11, plan `item-copies-surface`), found by the
  Antigravity diff review (`gemini-B1`) against a branch whose impl plan had
  tagged G18 on the same routes and **not** G3 — the `BEGIN IMMEDIATE` the
  plan correctly required is exactly what makes an in-block `logger.warning`
  a five-second stall. **When a plan adds `BEGIN IMMEDIATE` to a route, G3
  becomes live on that route**; the two entries travel together and a plan
  that cites one should be read for the other. Measured on the unfixed path:
  `POST /api/items/{id}/copies` with an unknown `location_id` answered 400
  after **5.01s** with **zero** rows in `log_entries`; after the fix, 0.01s
  and one row. Pinned by both properties in
  `tests/test_item_copies_routes.py::TestRefusalsDoNotLogUnderTheWriteLock` —
  the landed record is the deterministic half, the stopwatch names the cost.
- **Verify:** on a scratch DB, a `log_entries` insert on a second connection
  while a write transaction is open must still wait out the busy timeout
  (~5s) and fail — "no lock" means the contention behavior changed and this
  entry needs a re-check:

```bash
DATA_DIR=$(mktemp -d) python - <<'PY'
import sqlite3, sys
from app.database import init_db, get_db
init_db()
with get_db() as writer:
    writer.execute("INSERT INTO log_entries (timestamp, level, module, message)"
                   " VALUES ('t','INFO','g3','writer txn open')")
    try:
        with get_db() as second:
            second.execute("INSERT INTO log_entries (timestamp, level, module, message)"
                           " VALUES ('t','INFO','g3','second conn')")
    except sqlite3.OperationalError as e:
        print(f"locked as documented ({e}) — trap still exists"); sys.exit(0)
print("no lock — trap gone; retire or update G3"); sys.exit(1)
PY
```

- **Status:** documented.

## G4 — When adding an Alpine component to a template

- **Rule:** Every `x-data="name"` needs a matching `Alpine.data('name', …)`
  registration. The CSP build has no global fallback, so an unregistered name
  is not an error — the component simply never initialises and the panel sits
  inert.
- **And name it in the component-load guard.** `component-load-guard.js`'s
  `SCRIPTS` map must list the registration under the file that makes it, or
  losing that file is silent — five names had drifted out by 2026-09-23 (H-4).
- **Status:** linted — `make check-alpine` resolves every `x-data` name
  against the registrations under `static/js/`, and every registration
  against the guard's `SCRIPTS` map.

## G5 — When Alpine state is dereferenced in a template guard expression

- **Rule:** Write the guard as a **ternary**, not `&&`, whenever the guarded
  side is a *chain* (`x ? x.prop.length : ''`, never `x && x.prop.length`).
  Initializing the state to `false` rather than `null` is necessary but **not
  sufficient**. API payload nulls passed as plain function arguments are
  unaffected.
- **Why:** the CSP build's `&&` evaluates both operands before applying it,
  throwing when the left side is `== null` and the right dereferences a
  member. `x && x.prop` survives `false`; `x && x.prop.length` doesn't. A
  ternary is safe — its untaken branch never runs.
- **This entry said the opposite until 2026-08-23**: the Rule claimed
  `false` was handled, true only unchained — `/intake` followed it and still
  threw on every load for seven weeks. A satisfied rule doesn't prove the
  trap is closed; suspect the rule, not the code.
- **Evidence:** `907e732` (2026-07-05) for `false`-not-`null`; `ebf7bbc`
  (2026-08-23, issue #33) for the ternary fix. Issue #34 then blamed three
  *other* `/intake` expressions, byte-identical between a tree throwing all
  three and one throwing none — not the cause; eager `&&` elsewhere was.
  `ad76e3f` closed the last bare-identifier instance (`settings.html`);
  `3dfb03b` and
  `4cf94f2` added the lint and E2E guard that enforce it now.
- **Verify:** the vendored evaluator still throws on null — zero matches
  means the build changed and this entry needs a re-check:
  `grep -c "Cannot read property of null or undefined" static/vendor/alpinejs-csp-*.min.js`
- **Status:** partly linted: `make check-alpine` catches the statically
  visible forms — a bare-identifier guard root dereferenced two or more levels
  deep, or called as a method. A member-expression root (`x.y && x.y.z`) and a
  guard wrapped in parentheses both throw and both pass the lint, so the Rule
  above is still the authority.

## G6 — When syncing state from htmx lifecycle events

- **Rule:** Listen on `htmx:afterSwap`, not `htmx:afterSettle`, for anything
  that must run reliably. `afterSettle` fires on a ~20ms `settleDelay` timer
  and is cancelled by navigation — state written there silently never lands.
- **Why:** `browse.js` synced the querystring to sessionStorage on
  `afterSettle`; navigating right after a filter change cancelled the timer,
  so filter-restore no-opped and made its e2e test flaky. `afterSwap` fires
  synchronously on the same elements.
- **And htmx does not re-process what it swaps in via `hx-swap-oob`.** An
  OOB-swapped control's `hx-trigger` listeners die with the node they
  replaced, so the *second* sequential change to a swapped dropdown silently
  does nothing — the first works, which is why this shipped in every release
  up to 0.10.1 before a compose e2e caught it (`7d543cd`, 2026-08-20).
  `browse.js`'s `afterSwap` listener re-processes any filter control htmx
  doesn't know about, iterating the registry in `app/browse_filters.py`. A new
  OOB-swapped interactive control must either be a declared filter or arrange
  its own re-process. Inherited from G24, which retired around it.
- **The re-process restores htmx triggers only, not a plain
  `addEventListener`.** `browse.js:65` binds the sort `<select>`'s `change`
  listener (it persists `shelf-sort`) once, at load. So a server-driven change
  to a control's *contents* swaps the `<option>` out of band, never the
  `<select>`: `filter_counts_oob.html` swaps `#sort-option-author` for exactly
  this reason (#119, 0.52.0). htmx 2 parses the response through `<template>`,
  so a top-level OOB `<option>` survives the parse. Proposed as G122 by the
  0.52.0 diff review and folded in here, since the trigger is the same.
- **Contrary evidence, unresolved (2026-12-09):** reading-life-journal T6 OOB-swaps
  the read's Delete `<button>` (`hx-delete` + `hx-confirm`, `fragments/read_delete_button.html`)
  and a real-browser probe showed the swapped button fires its request with the
  fresh confirm, twice in a row, under the vendored htmx 2.0.4. Either the
  dropdown case above depended on its `hx-trigger`/`change` wiring, or htmx
  2.x now processes OOB content. Re-test the dropdown case before relying on
  either reading; the journal e2e (`tests/e2e/test_journal.py`, the Delete-count
  test) pins the button case.
- **Evidence:** `8a4ce0b` (2026-08-16, found as a latent bug during the
  community-plan T8 work; documented in `static/js/browse.js`).
- **Verify:** no listener on `afterSettle` remains, the vendored htmx still
  runs settle on a timer, and the OOB re-process loop still exists:

```bash
grep -rn "addEventListener('htmx:afterSettle'" static/js/   # expect no hits
grep -c settleDelay static/vendor/htmx-*.min.js             # expect >= 1
grep -n "htmx.process" static/js/browse.js                  # expect >= 1, in the afterSwap listener
```

- **Status:** documented.

## G7 — When an htmx fragment swaps table rows with `outerHTML`

- **Rule:** Put the `hx-get`/`hx-trigger`/`hx-swap` attributes on the `<tr>`
  itself, never on a `<td>` inside it. htmx 2.x's `outerHTML` swap inserts
  the response into the trigger element's `parentElement`, so attributes on
  a `<td>` nest incoming `<tr>` rows inside the sentinel row.
- **Why:** The list-view infinite-scroll sentinel did exactly this — rows
  rendered nested inside `<tr id="load-more">` and the table silently
  corrupted. Both row fragments now carry the attributes on the `<tr>`.
- **Evidence:** `7e70c9c` (2026-08-16, community-plan T2 correction).
- **Verify:** sentinel attributes sit on the `<tr>` (expect `hx-get` in the
  line following each match):
  `grep -A1 '<tr id="load-more"' app/templates/fragments/item_rows_page.html app/templates/fragments/item_grid.html`
- **Status:** documented.

## G8 — When a form or query param can appear more than once in a request

- **Rule:** Starlette's `QueryParams.get()` returns the **last** duplicate,
  not the first. With paired mobile/desktop inputs sharing a `name`, the
  losing input is whichever renders first — dedupe at the source
  (`hx-include` filters) rather than assuming first-wins.
- **Why:** The Browse filter-restore bug hit only the mobile `q` input and
  only when a different control fired — invisible in desktop testing.
- **Evidence:** `4e6228b` (2026-08-16, community-plan T4 correction).
- **Verify:** still true on the installed Starlette:
  `python -c "from starlette.datastructures import QueryParams; assert QueryParams('q=first&q=last').get('q') == 'last', 'behavior changed — update G8'"`
- **Also:** `QueryParams.keys()` is de-duplicated, so a loop over `keys()`
  cannot see a repeated key either. To detect or refuse a repeat, walk
  `multi_items()`. `/api/v1/items` refuses a repeat this way
  (`api-v1-surface` T4, `f9c3ff99`, 2026-11-29: the `tag=a&tag=b` test passed
  as a 200 until the loop moved off `keys()`).
- **Also, request headers go the other way:** `request.headers.get(name)`
  returns the **first** of a repeated header. To refuse a repeat (an identity
  header a proxy may append to rather than replace), read
  `request.headers.getlist(name)` and require exactly one value
  (`app/proxy_trust.py::read_header`, proxy-header-auth T4, `a62cf5cd`,
  2026-12-02).
- **Status:** documented.

## G9 — When middleware needs to read the request body

- **Rule:** `BaseHTTPMiddleware` consumes the ASGI receive stream once: a
  middleware that awaits the body must replay cached bytes to `call_next`
  (see `_replay_receive` in `app/main.py`), or every downstream handler
  gets an empty body.
- **Why:** The CSRF middleware originally ate the body and all POST routes
  broke at once. The failure is total but looks like a routing/validation
  bug, not a middleware bug.
- **Evidence:** `a40e64e` (2026-03-27, QA pipeline finding 4c).
- **Verify:** the replay mechanism is still in place (zero hits = re-check
  how the body is being restored before trusting middleware body reads):
  `grep -n "_replay_receive" app/main.py`
- **Status:** documented.

## G10 — When minting a JWT anywhere outside login

- **Rule:** Always pass the user's current DB `token_version` to
  `create_token()`. The parameter defaults to `1`, so a call site that
  omits it mints a token that is instantly invalidated for any user whose
  version was bumped (password reset, role change). Inside a request the
  resolved user carries it: `request.state.user["token_version"]`, read from
  the row by `get_current_user` (`bf643eb`, 2026-09-24). Mint from that,
  unless the route itself just bumped the version.
- **Why:** The display-name handler did exactly this — the refreshed JWT
  logged the user out on their next request, but only for users with a
  bumped version, so it passed casual testing.
- **Evidence:** `3c1248c` (2026-03-28, audit finding M2).
- **Verify:** the footgun default still exists (prints `1`; if the default
  is gone, retire):
  `python -c "import inspect; from app.auth import create_token; print(inspect.signature(create_token).parameters['token_version'].default)"`
  — then eyeball `grep -rn "create_token(" app/ | grep -v def` for any call
  site missing an explicit version.
- **Status:** documented.

## G11 — When adding a cover/image download source

- **Rule:** check **every** address before it is requested, and the final one
  (`str(resp.url)` against `is_allowed_cover_url`) after. `_download` follows
  redirects itself for this. A host that only passes a download on, and never
  serves the image, goes in `_REDIRECT_HOP_DOMAINS`, not in
  `ALLOWED_COVER_DOMAINS`: that list also admits addresses a caller supplies.
- **Before you tighten a check like this, walk the real chains hop by hop.**
  `archive.org` is the middle hop of every Open Library and Cover Art Archive
  cover, and no list named it. A plain per-hop check would have stopped them
  all, with every mocked test green.
- **Why:** Every source funnels through `_download()` in
  `app/services/covers.py`, which does this; a new source that fetches on
  its own re-opens the hole.
- **Evidence:** `3c1248c` (2026-03-28, audit finding H2); per-hop check
  `10056ccd` (2026-12-15, finding C-1).
- **Verify:** `python -m pytest tests/test_security_fixes.py -q -k RedirectHops`;
  the final-URL check is still in the shared downloader:
  `grep -n "str(resp.url)" app/services/covers.py` (expect ≥ 1, inside
  `_download`).
- **Status:** documented.
- **Since SR-covers (2026-11-29, `650bef4a`)** `_download` reads through
  `outbound.fetch_capped` (the body is capped while streaming) and writes
  through `covers.store_cover`, which refuses a non-image — an allow-listed
  host's HTML error page no longer becomes a cover. The scan preview and the
  Audiobookshelf cover now go through the same pair. A new source still
  fetches through `_download`; `tests/test_cover_single_writer.py` refuses
  any other writer into `COVERS_DIR`.
- **Watch — provider placeholder images (open, 2026-09-22).** `_download`
  rejects files under its 1,000-byte floor (Open Library's 1×1 pixel) and
  anything without image magic bytes, but not a real placeholder JPEG. Google Books serves a generic "image not available" picture for
  some volumes, and it is large enough to be saved as a real cover. The book
  path (`googlebooks.py`) has always had this gap. #144 extends it
  to magazine issues through the assisted periodical flow. No bad cover has
  been reported yet. If one is, detect the placeholder in `_download` (a
  content hash or known dimensions), so that every source gets the fix, not
  only the one that was reported.

## G12 — When security-reviewing user-supplied integration URLs

- **Rule:** Do NOT add RFC1918/loopback blocking to integration URL
  validation (Audiobookshelf, Ollama, OpenAI-compatible). Shelf is
  self-hosted: LAN and localhost endpoints are the *normal* case, and the
  accepted posture is admin-only settings + scheme/hostname validation.
- **Why:** This mistake already shipped once — the 2026-03-28 audit's SSRF
  fix added a private-IP block that broke real deployments and was removed
  six weeks later. A future security pass pattern-matching "server fetches
  user URL → SSRF!" will try to re-add it.
- **Evidence:** added `3c1248c` (2026-03-28), removed `1c783f9`
  (2026-05-12, "Fix settings page integrations broken on prod").
- **Verify:** `_validate_abs_url` in `app/routers/sync.py` checks scheme and
  hostname only: `grep -n "getaddrinfo\|ip_address\|is_private" app/routers/sync.py`
  (expect no hits; a hit means someone re-added the block — flag it).
- **Status:** documented.

## G13 — When adding a module-level cache that is read at request time

- **Rule:** Reset it in the autouse `_isolated_db` fixture in
  `tests/conftest.py`, exactly like `auth._cached_secret_key`,
  `crypto._cached_encryption_key`, and `nav._cached_settings` — otherwise
  state leaks across tests and failures appear in unrelated files.
- **Why:** Caching settings/keys at module level is this repo's standard
  pattern (cheap reads on every request), and the test-isolation hole it
  opens was fixed once already; each new cache re-opens it.
- **Evidence:** `da40615` (2026-08-19, conftest sandboxing fix);
  `cdf32ca` (2026-08-19, nav cache wired into the same resets);
  `03b93f0` (2026-08-24, issue #36 — `igdb._token_cache`, a cache that had
  been leaking across tests on `main` since IGDB was added).
- **A cache its writers invalidate is blind to a raw write.** An E2E test
  that backdates or inserts through sqlite directly, after the server has
  already populated a module cache, reads the stale value until the TTL
  lapses — `trash.expired_count()` holds for an hour. Seed before the first
  render that fills the cache, or trigger an invalidation through the app
  (`tests/e2e/test_trash.py` posts the unchanged retention setting;
  `a41b16d`, 2026-09-21). The unit suite's per-test reset hides this.
- **Verify:** the isolation suite still passes and the known caches are
  reset: `python -m pytest tests/test_conftest_isolation.py -q` and
  `grep -c "_cached\|_token_cache" tests/conftest.py` (expect ≥ 4). The
  second alternative is not decoration — not every cache is named `_cached*`,
  and a grep for that prefix alone silently under-counts.
- **Status:** documented.

## G14 — When a test file needs the FastAPI `app` object

- **Rule:** Import it **inside** the test function or a fixture, never at
  module level. Module-level imports run at collection, before the autouse
  fixture redirects `DATA_DIR`, so `app.main` captures the real paths and
  every later test in the process inherits them.
- **Status:** linted — `make check-tests`.

## G15 — When a helper written against `get_setting` is handed a `get_all_settings()` dict

- **Rule:** `get_all_settings()` returns only keys that have a **row** in the
  `settings` table, and overlays env values only onto those keys. A key
  configured purely by env var — `HARDCOVER_TOKEN` is the live case — is
  absent from that dict entirely, while `get_setting(db, key)` returns the env
  value with no row. So helpers that accept an optional settings dict
  (`nav.hidden_keys`, `nav._is_configured`, `nav.hideable_tab_states`) must
  either be called with **no argument** (reading through `_nav_settings()`) or
  be fed a dict built key-by-key via `get_setting` — never the raw
  `get_all_settings()` result, whenever an env-only key could change the
  answer.
- **Why:** The two accessors look interchangeable and agree on every DB-backed
  deployment, so the divergence surfaces only on env-configured installs and
  stays invisible to any test that seeds the DB. It nearly shipped in issue
  #22: the settings page would have rendered "Hidden until a Hardcover token
  is set" beside a Discover tab that the nav bar was displaying — the exact
  UI half-truth that issue existed to fix, inverted. Caught on paper by two
  independent plan reviews before any code was written.
- **Evidence:** `bd1ef81` (2026-08-19, issue #22 — the settings route calls
  `hideable_tab_states()` with no argument, and
  `tests/test_nav.py::test_an_env_provided_token_leaves_the_discover_row_unhinted`
  plus its helper-level sibling pin that contract; both fail if the dict is
  passed). Divergence itself predates this and is pinned by
  `tests/test_settings.py::TestGetSetting::test_env_var_used_when_no_db_value`.
- **Verify:** the divergence still exists (prints `DIVERGES`; `SAME` means
  `get_all_settings` learned env fallthrough and this entry retires):

```bash
DATA_DIR=$(mktemp -d) HARDCOVER_TOKEN=tok python - <<'PY'
from app.database import init_db, get_db, get_setting, get_all_settings
init_db()
with get_db() as db:
    a = get_setting(db, "hardcover_token")
    b = get_all_settings(db).get("hardcover_token")
print("DIVERGES" if (a == "tok" and b is None) else "SAME")
PY
```

- **Also:** two neighbouring facts that cost time on issue #39.
  (1) `SENSITIVE_KEYS` and `SECRET_ENV_VARS` are **not** the same set —
  `abs_url` has an env var but is not a credential, and `notify_url` /
  `anthropic_api_key` / `openai_api_key` are credentials with no env var. State
  keyed on one will not cover the other; see **G49**.
  (2) `SECRET_ENV_VARS` maps **settings-key → ENV_NAME**, so
  `'TMDB_API_KEY' in SECRET_ENV_VARS` is `False`. Iterate the **keys** when
  calling `is_env_override(key)` or building setting-keyed state
  (`app/routers/pages.py`); iterate **`.values()`** when reading or clearing the
  actual process environment (`tests/conftest.py`'s `_isolated_db`). Both loops
  read as "iterate the env vars" and only one is right in each place.
- **Status:** documented. Not a lint candidate as stated — deciding whether a
  given call site cares about env-only keys needs judgement, not a grep.

## G16 — When a sequence of sqlite3 statements mixes DDL and DML and must be atomic

- **Rule:** Wrap it in an explicit `BEGIN`. Under Python `sqlite3`'s default
  (legacy) transaction control an implicit transaction opens before **DML
  only, never before DDL** — so an `ALTER`/`CREATE`/`DROP` issued while no
  transaction is open runs in autocommit and lands immediately and alone,
  while the same statement inside an open transaction joins it and rolls
  back normally. The asymmetry means only the *first* statement of a cold
  sequence is exposed.
- **Why:** Issue #24 — a permanent upgrade crash-loop. Migration 15's ALTER
  autocommitted alone, the `INSERT INTO schema_version` that should have
  recorded it opened a transaction that died with the container, and every
  restart replayed the ALTER into `duplicate column name: manual_value`
  forever. It also explains the bug's confusing fingerprint: exactly one
  wedged column with later migrations still pending, because 16–19 joined
  the pending transaction and rolled back cleanly. The reporter's diagnosis
  ("sqlite3 commits DDL immediately") was plausible, competent, and wrong —
  that behavior was removed in Python 3.6.
- **Evidence:** `b9d3ccf` (2026-08-20, issue #24 / PR #25 by @exactmike).
- **Verify:** DDL must still run in autocommit while DML opens the implicit
  transaction. A failing first assert means sqlite3's transaction control
  changed and this entry needs a re-check:

```bash
python - <<'PY'
import sqlite3
db = sqlite3.connect(":memory:")
db.execute("CREATE TABLE t (a)")
db.execute("ALTER TABLE t ADD COLUMN b")
assert db.in_transaction is False, "DDL opened a transaction — re-check G16"
db.execute("INSERT INTO t (a) VALUES (1)")
assert db.in_transaction is True, "DML no longer opens the implicit transaction"
print("OK")
PY
```

- **Status:** documented.

## G17 — When writing deliberately-malformed SQL for a negative test

- **Rule:** Verify it actually raises before trusting it. SQLite's
  `ALTER TABLE ... ADD [COLUMN]` makes the `COLUMN` keyword **optional**, so
  the natural-looking typo `ALTER TABLE items ADD COLUM oops TEXT`
  *succeeds*, quietly adding a column named `COLUM` of type `oops TEXT`.
  Shapes that do raise: `ADD COLUMN 9bad TEXT` (unrecognized token),
  `ADD COLUMN` alone (incomplete input), `CREATE INDEX ix ON t (nope)`
  (no such column).
- **Why:** A negative test built on non-failing SQL asserts nothing. This
  exact string was specified in the issue #24 implementation plan and
  independently reasoned about as "produces a syntax error" by **two** plan
  reviews (Claude Code and Codex) before execution caught it — the shape is
  convincing enough to survive review, so the only reliable check is running
  it.
- **Evidence:** `2665630` (2026-08-20, issue #24 T3 defect-propagation
  tests).
- **Verify:** the plausible typo still silently succeeds — if this starts
  raising, SQLite tightened its parser and the entry can be relaxed:

```bash
python - <<'PY'
import sqlite3
db = sqlite3.connect(":memory:")
db.execute("CREATE TABLE items (a)")
db.execute("ALTER TABLE items ADD COLUM oops TEXT")
cols = [r[1] for r in db.execute("PRAGMA table_info(items)")]
assert "COLUM" in cols, "SQLite now rejects the optional-COLUMN typo — relax G17"
print("OK — still silently creates:", cols)
PY
```

- **Status:** documented.

## G18 — When acting on a set that was read before taking the write lock

- **Rule:** Re-check the specific row under the lock. `BEGIN IMMEDIATE`
  serializes writers, but a snapshot taken *before* it is stale by the time
  the lock is granted — another writer may have committed while you waited.
  Read, act, and record inside the same transaction.
- **This is not a migration rule.** Its evidence is a migration, so plans keep
  filing it under "no migration → not triggered" and skip it. The trigger is
  the *shape*: any guard-then-write route qualifies. `get_db()` gives you a
  connection with sqlite3's default deferred isolation, which opens no
  transaction for a bare `SELECT` — so a route that counts rows, decides, and
  then deletes takes its write lock only at the DELETE, and anything committed
  in that window is acted on blind. `db.execute("BEGIN IMMEDIATE")` must be
  the **first** statement in the `with get_db()` block, above the guard query.
- **"Already holds the lock" is a claim to grep, not to trust.** Issue #125's
  design said `manual_add` "already holds the lock across its guard"; the
  route had no `BEGIN IMMEDIATE` at all, and adding a promotion write there
  would have created exactly this shape. `grep -n "BEGIN IMMEDIATE"` the file
  before filing a site as compliant (`6bd583a`, 2026-09-16).
- **Why:** `_run_migrations` samples `applied` once before its loop. Two
  overlapping runners both saw the same pending set; the one that lost the
  `BEGIN IMMEDIATE` race then tolerated the winner's duplicate column and
  died on `UNIQUE constraint failed: schema_version.version`, crashing one
  startup while the database itself stayed consistent. Reachable on a single
  container then, not just multi-replica: the backup-restore endpoint ran
  `init_db()` against the live database while a boot could be in progress.
  Since 2026-12-23 a restore migrates its own temp file instead
  (`app/services/db_restore.py`), so only overlapping boots are left.
- **Evidence:** `b9d3ccf` (2026-08-20, found by the Codex plan review of
  issue #24 and reproduced in
  `tests/test_items.py::TestManualValueMigration::test_overlapping_runners_do_not_double_apply`).
  Second instance, non-migration: `dcd2771` (2026-08-20, issue #29). Adding a
  cascade delete to `delete_borrower` turned its active-loan guard into a
  read-before-write: a checkout committed between the guard and the DELETE
  would have been destroyed as "history". The foreign key had been making that
  interleaving fail safe, and the cascade removed that accidental protection —
  a plan review caught it, the impl plan had filed G18 as "not triggered, no
  migration". **Whenever a fix removes a constraint that was implicitly
  serializing something, re-ask what was holding the invariant.**
  Third instance, found but **not fixed**: the Antigravity diff review of
  `feat/intake-media-lookup` (2026-09-03) read the shape correctly in
  `_confirm_one` (`app/routers/intake.py`) — step 1's title guard runs in its
  own `with get_db()` block that closes before the insert, and steps 4a/4 share
  the insert's block but never issue `BEGIN IMMEDIATE`, so all three guards
  read outside the write lock. It is **pre-existing**, not introduced by that
  branch: the reviewer attributed the race to the new step 4a and closed
  `REJECT` on that basis, and triage reversed the attribution — 4a *narrows*
  the window, because before it a lookup-resolved title got no dupe check at
  all and a duplicate landed unconditionally rather than only under a race.
  Deferred to [#83](https://github.com/dgahagan/shelf/issues/83) as a change to
  the route's transaction discipline. **A guard that is new is not thereby the
  guard that created the hazard** — check whether the shape predates it before
  rating the finding, and check whether the new code made the window wider or
  narrower.
  **Fourth instance, and the one that says how far the shape spreads:** issue
  #83, fixed 2026-09-05 across `feat/issue-83-dupe-guards-under-lock`. The
  survey that plan ran found the same guard-in-one-block, insert-in-another
  shape in **four** routes, not the one the issue named — photo intake's
  confirm (`intake.py`), the game and DVD adds (`items_catalog.py`) and the
  Hardcover add-to-shelf (`hardcover.py`). Three of them had no constraint
  behind the key at all, so the transaction was the whole of the defence.
  **When one instance of this shape turns up, grep for the rest before
  scoping the fix** — `git grep -n "with get_db"` per router and look for two
  blocks with a decision between them; the cost of the fourth site was the same
  idiom a fourth time, and the cost of finding it late would have been a second
  plan.
  **Fifth instance, found and not fixed:** Shelf Fill's scan route
  (`shelf_fill_scan`, `app/routers/shelf_fill.py`) reads the location and the
  labelled copy and places it inside a bare `with get_db()` — no `BEGIN
  IMMEDIATE`. Plan `audit-sessions` T4 (`b4d3068`, 2026-10-20) added a
  missing-mark clear there and deliberately did not widen the task; the clear
  re-reads `copies_live`, so the worst race clears a mark late. Fix with the
  route's transaction discipline, not per call.
  **The second thing that instance taught: no test had to fail.** None of the
  three sibling routes had *any* duplicate-outcome test — only rejection-case
  boundary tests — so the guards could have been moved anywhere, or broken
  outright, with a green suite. A lock probe pins *where* the guard reads; it
  says nothing about what the route answers. Add the outcome test too, or the
  probe is the only thing standing between the route and a silent regression.
  **Sixth instance, found and not fixed:** the merge route (`merge_items`,
  `app/routers/items.py`) reads the kept row and its loan guard
  (`item_merge.active_loan_ids`) in a deferred transaction and takes the write
  lock only at its first `UPDATE`. A design plan filed it as "merge holds its
  own transaction" — it holds *a* transaction, not the lock. Plan
  `duplicate-audit` (2026-10-21) gave the route its first UI and left the
  route out of scope; a loan committed between the guard and the reparent can
  leave the kept row with two open checkouts. Fix with `BEGIN IMMEDIATE` as the
  route's first statement.
  **Seventh instance: the stale value was the clock.** The reading-goal route
  read the year, then waited for the lock across New Year, and cleared the old
  year's goal (diff review codex B1, 2026-12-11). A date that decides a write
  is read after the lock, like a row.
- **Verify:** all four regression tests must still pass — the migration one
  drives a second runner to completion inside the first runner's snapshot read,
  and the route ones probe from inside the guard that a rival writer is already
  locked out:

```bash
python -m pytest tests/test_items.py -k overlapping_runners -q
python -m pytest tests/test_checkouts.py -k guard_reads_under_write_lock -q
python -m pytest tests/test_intake.py -k under_the_write_lock -q
python -m pytest tests/test_catalogue_add_boundaries.py tests/test_hardcover_isbn_funnel.py \
  -k write_lock -q
```

- **Status:** documented.

## G19 — When changing a file listed in the service worker's PRECACHE

- **Status: retired** (2026-08-24) — `SW_VERSION` is now *derived* from the
  precache digest, so the trap it described cannot occur. See the Graveyard.
  The id is kept because ~250 plan and review documents cite it.

## G20 — When syncing `shelf/` to the public repo after a PR was merged upstream

- **Status: retired** (2026-08-24) — folded into the canonical release
  procedure (`../CLAUDE.md` §Releasing Shelf, step 5), which previously
  contradicted this entry by recommending the very `git apply -p2` it warns
  against. See the Graveyard.

## G21 — When an E2E test needs to wait on page state

- **Rule:** Don't reach for `page.wait_for_function` — it needs `eval()`,
  which this app's CSP refuses, so it times out somewhere unrelated instead of
  failing where it is written. Poll from Python with `page.evaluate` in a
  loop. Exactly one call site is exempt: the service-worker wait, which has to
  run in the page.
- **Sibling:** **G83** governs *what* to wait for after a click, where this
  governs *how* to poll page state under the CSP. Same script enforces both.
- **Status:** linted — `make check-tests`.

## G22 — When comparing an author name against a metadata source's author

- **Rule:** Use `app/services/authors.matches()`. Never write a fresh
  substring test (`wanted in found.casefold()`) — it rejects the same person
  written any other way, and the only symptom is missing cover art.
- **Why:** Sources disagree on spelling in three routine ways: diacritics
  (`Stanislaw` vs `Stanisław`), abbreviated middle names (`Richard P.` vs
  `Richard Phillips`), and dropped middle initials (`James Duane` vs
  `James J. Duane`). Photo intake is worst affected, since the vision model
  transcribes what is printed on the spine. Note NFKD alone is not enough:
  stroked letters (`ł ø đ ħ`) do not decompose and need the explicit fold
  that `authors.normalize()` applies.
- **Evidence:** `54388c4` (2026-08-20). Three copies of the broken check had
  drifted into `routers/items.py`, `routers/intake.py` and
  `services/synopsis.py`; 3 of 11 books in the project's own demo GIF lost
  their covers to it.
- **Verify:** no module has grown its own copy again (expect no output), and
  the shared helper still handles the regressions:

```bash
grep -rn "in found.casefold()" app/ | grep -v services/authors.py
python -m pytest tests/test_authors.py -q
```
- **And `normalize()` is now an identity key, not only a matcher.** The author
  index (#117b) keys each author on `" ".join(normalize(name))`, so a fold that
  drops characters no longer just misses a cover — it merges or loses people.
  It used to split on `[^a-z0-9]`, which deleted every non-Latin letter
  (`刘慈欣` → `[]`, and `matches("Лев Толстой", "Лев Толстой")` was `False`);
  it now splits on non-word runs in any script. Any change to `normalize()`
  changes stored identities too, so it needs a `PARSER_VERSION` bump in
  `app/services/authors.py`, which re-indexes on the next boot. Never key
  identity on `matches()` (it merges "J. Smith" into "John Smith"). Evidence:
  plan-review codex R1, `3393148` (2026-09-28).
- **Status:** documented.

## G23 — When capturing a demo or screenshot right after a photo-intake import

- **Rule:** Wait for cover art to land before capturing. Poll the DB until
  `cover_path IS NULL` stops changing — do not trust the Done panel.
- **Why:** `/api/intake/confirm` fires `_enrich_import_covers` through
  `asyncio.create_task` and returns immediately, so the Done panel renders
  before any cover exists. Enrichment is serial with up to three network
  round-trips per book, so eleven books can take a minute. A capture that
  cuts straight to Browse shows a wall of blank covers that looks like a bug.
- **Two more ways a recapture ships something embarrassing** (both found
  recapturing `screenshots/photo-intake.png`, `e21c54f`, 2026-08-23):
  - **A banner added since the last shot lands in the frame.** The 0.16.1
    low-res advisory fires for `tests/fixtures/intake/eleven_books.jpg`
    (770×1022), so the reshoot put "This photo may be too small to read"
    above the card the README is illustrating. Route `**/api/intake/plan`
    with a clean plan rather than hunting for a fixture that dodges it —
    and diff the new shot against the old before committing, because a
    capture script that "worked" is not a shot that looks right.
  - **`display_name` is baked into the JWT** (`app/auth.py:63`), so the nav
    kept saying `E2E Admin` after a `UPDATE users SET display_name` — the
    page reads the token, not the row. Clear cookies and log in again.
  - **Shoot from `data-dev/demo-seeded`, never from `make seed-dev`.** The
    name suggests demo data, but `seed-dev` copies **prod's** `shelf.db`
    (`Makefile:260`), so a public screenshot taken there carries the real
    library's titles. Copy `data-dev/demo-seeded` (32 curated items, all with
    covers) into a scratch dir and point a throwaway uvicorn at it with
    `DATA_DIR`. Its schema is old, so the app migrates it on boot, and the
    password column is `users.password`. Found when `plan-wrapups` T5 named
    `seed-dev` as the safe source (`4327e47`, 2026-09-30).
- **Evidence:** `f618b11` (2026-08-20) — the previous demo GIF was recorded
  this way and shipped for six weeks showing four cover-less books.
- **Verify:** the import path is still fire-and-forget (expect 1 hit; if it
  becomes awaited, this entry retires):

```bash
grep -n "create_task(items_common._enrich_import_covers" app/routers/intake.py
```
- **Status:** documented.

## G24 — When adding a filter parameter to Browse

- **Status: retired** (2026-08-24) — the filter set is declared once in
  `app/browse_filters.py` and everything else derives from it. See the
  Graveyard. The id is kept because existing plan and review documents cite it.

## G25 — When adding a metadata column that should be captured at item creation

- **Status: retired** (2026-08-24) — there is one insert path now,
  `app.services.item_write.insert_item`. See the Graveyard. The id is kept
  because existing plan and review documents cite it.

## G26 — When parsing records from a national-bibliography source (MARC21 or flat JSON)

- **Rule:** Two normalizations are mandatory, or the data is subtly wrong:
  (1) MARC21-xml text arrives as **decomposed (NFD) Unicode** — "Köhlmeier"
  is `o` + combining diaeresis — so normalize every extracted subfield to
  NFC before storing (`bib_normalize.nfc` is the shared helper; `dnb._text`
  routes every subfield through it), or search/display
  diverges from NFC text from other sources; (2) **700 added entries are
  not authors** by default — translators/editors carry `$4 trl` / `$e
  Übersetzer` relators, so filter 700 to author relators (`$4 aut`, `$e
  Verfasser*`, or no relator at all) before joining into `authors`
  (`dnb._is_author_relator`) — and a 700 carrying `$t` is a name/title
  entry for a *related work*, not a second author, so skip it and
  de-duplicate the rest through `authors.matches()` (G22); (3) DNB wraps a
  title's article and a name's particle in **C1 non-sorting markers**
  U+0098/U+009C (`&#152;Der&#156; Kontrabaß`) — they survive NFC, render as
  boxes and break LIKE search, so `bib_normalize.nfc` drops the C1 block
  before normalising (found live by the bib-normalize test drive; none of
  the original fixtures carried one). The registry in `app/services/national.py`
  makes new providers one file + one line — a copy that skips either step
  looks correct in every quick test.
- **Why:** Both defects are invisible in ASCII-only fixtures and
  single-author books: the NFD form renders identically in a terminal, and
  most records have no 700 entries. The DNB client's first fixture
  (Hawking) shipped both traps at once — two translators would have joined
  the authors string, in NFD.
- **Evidence:** `2d8ba6f` (2026-08-20, intl-metadata T2 — both caught
  during orchestrator review of the first real fixtures).
- **Verify:** the shared client still normalizes and filters:

```bash
grep -n 'bib_normalize.nfc' app/services/dnb.py      # expect >= 1 (via _text)
grep -n 'normalize("NFC"' app/services/bib_normalize.py   # expect >= 1
python -m pytest tests/test_dnb.py -q                # translator-exclusion asserted
```

  (The NFC call moved from `dnb._text` into `bib_normalize.nfc` on
  2026-09-01, plan `bib-normalize`; the old single-file grep now returns 0
  on a correct tree. A new provider that builds its strings through
  `bib_normalize` gets NFC for free — the trap left is a provider that reads
  a payload field *without* going through it.)

- **Updated 2026-09-02** (`bfce266`, plan `issue-55-sbn-provider`): the first
  **flat-JSON** provider, SBN, met all three clauses in its own dialect, which
  is why the heading no longer says MARC21. What the format changes and what
  it does not:
  - **The relator trap survives the format change.** SBN has no `$4`/`$e`
    relators, but its `nomef` facet reads exactly like a richer author list
    and is not one — for ISBN 9791221200454 it holds `turconi, stefano`, the
    *illustrator*, beside the author. Authors come from `autorePrincipale`
    alone. Whatever the format, ask of any name-bearing field whether the
    source promised you **authors** or merely **names**.
  - **A facet is an aggregate, not a per-record field.** SBN's `lingua` facet
    is computed over every record the query matched, not over the record you
    selected, so reading it for a multi-record response attributes one book's
    language to another. Read an aggregate only when it is unambiguous (here:
    exactly one value) and leave the field unset otherwise.
  - **NFC is free only if you route through `bib_normalize`** — unchanged, and
    the reason `sbn.py` builds every stored string with `split_title` /
    `invert_name` / `split_publication` / `to_iso639_1` and reads nothing off
    the payload directly.
  - **An identifier's formatting is not consistent within one response.** For
    that same ISBN, the two records carrying the queried ISBN spell it
    unhyphenated while the two carrying a different one spell it hyphenated.
    Normalize before comparing; a `==` against the raw field is right for half
    a payload and wrong for the other half. See **G74**, which is where the
    comparison itself belongs.

- **Status:** documented.

## G27 — When treating a portable archive export as an undo for deleted rows

- **Rule:** It is not one. Portable **merge** import restores `checkouts` and
  `reading_log` rows only for items the import **newly creates**; for an item
  that already exists in the destination it matches and skips the dependent
  rows. So exporting before a destructive change and re-importing after does
  **not** put the history back. Real recovery is a full pre-change database
  restore (discarding everything since) or an import into a fresh/empty
  library. Never write "the archive export is the recovery path" into a design
  doc without checking which rows actually come back.
- **Why:** The skip is deliberate — attaching history to matched items would
  duplicate it on every repeat import — but it makes a superficially
  successful import look like recovery. The borrower gets recreated by name,
  the item is right there, and the loan rows are silently still gone. That
  reads as "restored" to anyone not diffing row counts. It is doubly
  dangerous in a design doc, where it can be used to justify a destructive
  default ("it's undoable") that is not undoable at all.
- **Evidence:** found by the Codex plan review of issue #29 (2026-08-20) in
  `.devdocs/archive/completed/plan-issue-29-borrower-delete.md`, where a pre-delete export was
  offered as the recovery path for cascade-deleted loan history; corrected
  before any code was written. Mechanism: `_apply_create` in
  `app/services/archive_apply.py` hands back an `id_map` entry for a created
  item only (a restored or updated one returns none), `_land` writes it after
  the record's savepoint is released, and `_merge_reading_log` /
  `_merge_checkouts` in `app/services/archive_history.py` skip every
  dependent row whose item is not in `id_map`, pinned by
  `tests/test_archive.py::TestPlanSummary::test_reading_log_and_checkouts_count_created_items_only`.
- **Verify:** the skip must still be the pinned behaviour:

```bash
python -m pytest tests/test_archive.py -k reading_log_and_checkouts_count_created_items_only -q
```

- **Status:** documented.

## G28 — When an E2E test handles a `confirm()`/`alert()` dialog

- **Rule:** Record the dialog message and assert on what was recorded — never
  just `page.on("dialog", lambda d: d.accept())` followed by "and the row is
  gone". If the confirmation is missing, empty, or its listener is broken, the
  plain form still submits, the row still disappears, the handler never fires,
  and the test passes over a dead confirmation.

```python
messages = []
def accept(dialog):
    messages.append(dialog.message)
    dialog.accept()
page.once("dialog", accept)
remove_button.click()
assert messages == ["Delete location 'Shelf A'?"]
```

- **Why:** This is the only place the CSP-dead-handler class is visible at all
  — inline `onclick="return confirm(...)"` is silently refused by
  `script-src 'self'`, and unit tests, which assert on server-rendered HTML,
  cannot see it. An accept-and-assume test converts the one gate that could
  catch it into a rubber stamp. The same reasoning applies one layer down: a
  unit test asserting `data-confirm` is merely *present* passes on
  `data-confirm=""`, so assert the exact string there too.
- **Evidence:** `1709fc2` (2026-08-20, issue #29). The blind spot was found by
  the Codex plan review before the tests were written, and the finished pins
  were mutation-checked: deleting the delegated submit listener fails 4 of 4,
  and restoring the dead inline `onclick` — the exact state shipped in
  v0.10.1 — fails 3 of 4. Two older call sites had the same blind spot;
  `tests/e2e/test_item_crud.py`'s delete test was tightened on 2026-08-22
  (`fab8e05`, item-detail-hidden-fields T5) to record the message. It was
  removed on 2026-12-24: `tests/e2e/test_trash.py`'s delete-and-restore test
  records the same dialog. The last bare handler,
  `tests/e2e/test_csrf_and_xss_fixes.py`'s bulk-delete test, was tightened in
  the Lever 1 verification-gate branch (2026-08-24): it now records the message
  and pins it to `Delete <n> items?` with `n >= 1` — the shared session DB makes
  the exact count unstable, so the shape is pinned rather than the number.
  Mutation-checked: commenting out the `confirm()` in `browse.js` fails it with
  `expected exactly one confirm(), got []`. **Every dialog handler in the suite
  now records its message**, so the Verify grep below should stay all-green.
- **Recording is not enough if the dialog is optional.** A handler that
  asserts "no dialog when nothing is at stake, else the exact text" is
  vacuous whenever the shared session DB happens to hold nothing at stake,
  which is every clean run. `tests/e2e/test_feature_sweep.py`'s `lending_off`
  fixture took the no-dialog arm on every run until the Codex diff review of
  `plan-feature-profiles-sweep` (2026-09-28). Seed the state that makes the
  dialog fire, remove it in teardown, and assert the exact text; a no-dialog
  case, if wanted, is a separate test.
- **Verify:** every dialog handler in the e2e suite records its message —
  each hit below should sit next to an assertion on the recorded list:

```bash
grep -rn 'on("dialog"\|once("dialog"' tests/e2e/
```

- **Status:** documented.

## G29 — When a background or bulk sweep selects items by `cover_path IS NULL`

- **Rule:** Filter to book media types before handing the rows to
  `resolve_missing_cover`. Its title-search fallback
  (`_search_isbn_for_item`) accepts the first Open Library hit when the item
  has no authors — `authors.matches(None, found)` returns `True` by design,
  "nothing to check against" — and then **stores the found ISBN** on
  ISBN-less items. For DVDs, video games and CDs that means a novel's cover
  and a book ISBN written onto the disc.
- **Why:** Non-book items are routinely cover-less (an IGDB/TMDb poster miss
  stores nothing), and every unit test mocks the search, so the wrong-cover
  path is invisible until real data. Until issue #27 the only way in was the
  admin-invoked Retry Missing Covers button; the cover queue's startup
  requeue would have made it automatic, on every boot, for everything added
  in the last 48h. `cover_queue.COVER_REQUEUE_MEDIA_TYPES` is the filter.
- **Evidence:** caught on paper by the issue-27 plan review (R1) before the
  sweep became automatic; filter shipped in `10caf32` (2026-08-21). Mechanism
  at `app/routers/items.py` (`resolve_missing_cover` → `_search_isbn_for_item`)
  and `app/services/authors.py:86-87`.
- **Then it actually happened.** Live QA of that same branch found the
  *admin* Retry Missing Covers sweep — which the plan did not filter, because
  it predated the plan — writing Dune the novel's ISBN (`9780425038918`) and a
  180×283 book cover onto a cover-less DVD row titled "Dune". Fixed in
  `39b4e9f` (2026-08-21) by filtering both `bulk_retry_covers` and
  `bulk_retry_covers_stream`. **The lesson worth carrying: documenting a rule
  is not the same as enforcing it.** When you add an entry here because one
  call site was fixed, grep for the *other* call sites in the same commit —
  this entry shipped with two live violations of its own rule still in the
  tree, one of them the user-facing button.
- **Third instance, pre-emptive** (`feat/intake-covers`, 2026-08-22): per-row
  media type turned photo-intake confirm into a *new* producer of authorless,
  ISBN-less non-book rows feeding the same hand-off. Rather than filter at the
  new producer, the filter moved into the shared hand-off
  (`items._enrich_import_covers` → `cover_queue.filter_cover_eligible`), which
  also closed the latent instance behind CSV import. **Filter at the shared
  choke point, not at each producer** — a fourth producer then arrives safe by
  default.
- **Fourth instance, a single-item route** (`feat/cover-editions`, 2026-10-19,
  codex-B2): the sweeps were all filtered, and then #154 rewrote the per-item
  **Retry ISBN** button (`items_covers.retry_cover`) to call
  `resolve_missing_cover` for every media type — a route that had always made
  one exact `download_cover` call. The button shows on every cover-less item
  with an `isbn`, and a DVD's UPC lives in `isbn` (`items.py`), so one click
  on a cover-less DVD wrote a novel's cover. **This rule is not about sweeps;
  it is about the hand-off.** Any caller of `resolve_missing_cover` — sweep,
  queue, import, or one button — filters to `BOOK_MEDIA_TYPES` first. Pinned
  by `tests/test_retry_cover.py`, whose title-search stub raises if reached.
- **Verify:** the permissive match still exists (a failing assert means the
  helper changed and this entry needs re-checking), and no sweep is
  unfiltered:

```bash
python -c "from app.services.authors import matches; assert matches(None, 'Anyone')"
grep -n "cover_path IS NULL" app/routers/*.py app/services/*.py
# 7 hits as of 2026-09-09. Read each: it is a query, prose about a query, or a
# predicate held in a constant. Every *query* must be book-filtered,
# admin-invoked, or human-decided (the fifth kind, added below).
```

  **Do NOT re-add the `| grep -E 'SELECT|UPDATE'` second stage this line used to
  carry.** It was there to drop prose, and it also drops any sweep whose
  predicate does not share a line with its verb — which is what
  `app/routers/cover_review.py:74` does:

  ```python
  _QUEUE_PREDICATE = "i.cover_path IS NULL AND i.cover_review_dismissed = 0"
  ```

  Extracting a predicate into a named constant is *good practice*, and it made
  the newest `cover_path IS NULL` sweep in the codebase **completely invisible
  to this guard**. Measured 2026-09-09 while adding that very sweep: the
  two-stage grep reported 4 hits and the bare grep reports 7.

  **It was hiding two sweeps, not one.** `app/services/home_dashboard.py:27`
  has been invisible to this Verify line for as long as it has existed, for a
  different reason with the same shape — its predicate sits on a `"WHERE …"`
  continuation line while the `SELECT` is on the line above:

  ```python
  "WHERE cover_path IS NULL OR TRIM(cover_path) = ''"
  ```

  So the filter did not merely fail on a new style of code; it had already
  failed on ordinary wrapped SQL and nobody noticed, because a guard that
  under-reports looks exactly like a guard that is passing. A guard that
  silently stops covering the thing it exists to cover is worse than no guard,
  so the filter is gone and the cost is that you must read the hits.

  (`home_dashboard.py` is a dashboard statistic rather than a sweep — it hands
  its rows to nobody — so it was never a violation. That it went unread for
  months is the point.)

  **The bare grep matches prose, not only SQL** (G53's shape, in a Verify line
  rather than a guard). `feat/cover-picker` added a docstring at the
  `cover-remove` route explaining that removal re-arms this very requeue — a
  correct comment, and a hit that is neither book-filtered nor admin-invoked
  because it is not a query at all. Filtering on `#` does **not** drop it,
  because the offending line is inside a docstring. Read any surviving hit
  before filing it as a violation.

  **The fifth kind of legal sweep: human-decided.** The cover review queue
  (`app/routers/cover_review.py`) selects on `cover_path IS NULL` with **no
  media-type filter at all** — deliberately, because that is the whole point of
  it: Retry Missing Covers cannot reach a DVD, a game or a CD, and those are
  the items the automatic chain is worst at. It is legal here because the rows
  are rendered for a person who chooses from `covers.search_covers` (which
  dispatches by media type), and **nothing in that module reaches
  `resolve_missing_cover` or `_search_isbn_for_item`** — the property this
  entry actually cares about. That is enforced by a test asserting the module's
  source contains no call to either, plus a database-level pin that picking a
  cover for an ISBN-less DVD leaves `isbn` NULL. **Adding a "retry
  automatically" button to that page reintroduces the Dune defect**, and the
  unfiltered predicate is what would make it worse than the original.

  Two sweeps gained a `cover_review_dismissed = 0` clause at the same time:
  `cover_queue.requeue_recent_missing` (so a human's "not available" verdict is
  not overridden on every boot) and `pages.py`'s Settings count. The two bulk
  Retry Missing Covers queries deliberately did **not** — see that decision in
  the cover-attention-queue plan; the short version is that with no un-dismiss
  path in the UI, the sweep is the only way an accidental dismissal comes back.

- **Status:** documented. The Verify grep is a candidate for promotion to a
  lint, and the constant-predicate blind spot above is the reason it should be:
  a grep that a routine refactor can defeat wants to be a test.

## G30 — When setting or "tidying" anything that paces Open Library

- **Rule:** Two separate published limits, and one of them depends on a
  request header:
  - **`covers.openlibrary.org`** — cover access by keys *other than*
    CoverID/OLID (i.e. ISBN/LCCN/OCLC) is capped at **100 requests per IP
    per 5 minutes**, returning **403 Forbidden** past it. That is a 3.0s
    interval, and `HOST_RATE_LIMITS` must not go below it. ID-keyed URLs are
    unlimited but share the host, so a per-host limiter cannot tell them
    apart and must pace for the limited one.
  - **`openlibrary.org`** — **1 req/s by default, 3 req/s only for
    identified requests**: a `User-Agent` carrying the app name *and contact
    information*. `openlibrary.USER_AGENT` carries a project URL for exactly
    this reason. **If that contact is ever dropped, the 0.34s interval
    becomes a policy violation** and must go to 1.0.
- **Why:** both failures are silent. A 403 is not transient, so
  `outbound.fetch` correctly does not retry it, `covers._download` reads the
  non-200 as "no cover", and a bulk import just goes blank past ~100 items —
  the exact symptom of issue #27, with a throttle that *looks* generous. And
  a User-Agent reads like cosmetic string cleanup, so nothing connects
  editing it to a rate-limit table in another file. Every test mocks the
  host, so neither shows up before real data.
- **Evidence:** figures confirmed live from
  https://openlibrary.org/dev/docs/api/covers ("Currently only 100
  requests/IP are allowed for every 5 minutes") and
  https://openlibrary.org/developers/api, during issue-27 T1 (2026-08-21,
  `ce1003c`); the User-Agent gained its contact URL in `4c98146` after that
  check found the existing header did not earn the 3/s rate.
- **Verify:**

```bash
python -c "from app.config import HOST_RATE_LIMITS as H; assert H['covers.openlibrary.org'] >= 3.0"
python -c "from app.services.openlibrary import USER_AGENT as U; assert 'http' in U, 'no contact -> openlibrary.org must be 1.0'"
```

- **Status:** documented; both halves linted by
  `tests/test_outbound.py::test_openlibrary_covers_interval_is_at_least_three_seconds`
  and `tests/test_outbound_clients.py::test_user_agent_carries_contact_info`.

## G31 — When writing a test that pins a race, an ordering rule, or a bug you just fixed

- **Rule:** Run the new test against the **broken** implementation before
  trusting it. Revert the fix (or hand-mutate it), confirm the test fails,
  then restore. A pin that passes both ways is worse than no pin: it reads
  as coverage and defends nothing.
- **Why:** concurrency and ordering assertions are unusually good at looking
  right while asserting the wrong property. Two instances in one branch:
  - The issue-27 plan *specified* a rate-limiter race pin as "assert the
    second caller observed the first's updated timestamp", implemented by
    counting sleeps — but **both** the locked and the unlocked limiter sleep
    twice, so it passed against a deliberately unlocked `acquire()`.
    Rewriting it against a fake monotonic clock that the patched sleep
    advances — asserting the two callers *return* an interval apart — made
    it fail on the broken shape (`assert 0.0 >= 0.05`).
  - `tests/test_security_fixes.py::TestCoverRedirectValidation`'s "rejects"
    test kept passing after `_download` moved to `outbound.fetch`, purely
    because the now-unused `AsyncMock` returned a non-200, which happened to
    be the expected reject. Its sibling failed outright, which is the only
    reason anyone looked.
  **`git stash` is the wrong revert tool once the change is committed.**
  `git stash push -- <file>` on a file with no working-tree diff stashes
  nothing, the test runs against the *fixed* code, passes, and `git stash pop`
  answers `No stash entries found` — which is the only sign anything went
  wrong, and it is easy to read as noise. Use `git checkout <base-sha> --
  <file>`, run, then `git checkout HEAD -- <file>`. Hit twice on 2026-09-08
  (issue #116 T10), independently, by the orchestrator and by the task's own
  subagent. Stashing is still correct *before* the task's commit, which is why
  it works most of the time and fails exactly when a later task re-checks an
  earlier one's pin.

  **And `git checkout` is the wrong revert tool while the work is still
  uncommitted — the exact mirror of the above, and it destroys more.** The
  paragraph above prescribes `git checkout HEAD -- <file>` to undo a mutation,
  which is right *after* the task has committed. Run the same command during a
  task whose changes are not committed yet and it discards **the whole task's
  work in that file**, not just the mutation — silently, with no stash to pop
  and nothing to say it happened beyond a file that suddenly reads like `main`.
  Before the commit, copy the file aside first (`cp <file> /tmp/<file>.bak`) and
  restore from the copy. Hit 2026-09-19 on `feat/pr-generated-assets` T2 by the
  orchestrator, one task after reading this entry: the subagent's finished,
  reviewed, unstaged edits to `scripts/stamp_sw_version.py` were wiped by the
  restore step of a mutation pass and had to be reconstructed from the diff in
  the review. **The rule is: pick the revert tool by whether the work is
  committed, not by which command the entry you last read happened to name.**

  A cheap corollary: when a test mocks a transport by method name
  (`client.get`), changing which method the code calls silently detaches it
  rather than failing it.
  Two more ways a pin survives its own mutation, both found on
  `feat/intake-covers` (2026-08-22):
  - **A fallback branch absorbs it.** The title-guard matrix's
    whitespace-only row was meant to pin the whitespace collapse, but with
    the collapse removed the two titles still scored 0.926 on the similarity
    fallback and the row passed. Ask which *branch* of the implementation
    your pin actually lands in, not just which behaviour it describes; the
    fix was a second row whose damage is large enough to miss the fallback.
    The same shape turned up in `authors.join_names` (2026-09-17, `e1b1f1b`):
    without the blank filter, an all-blank input still returns `None`,
    because `", ".join([""]) or None` is `None`. Only a row that mixes blanks
    with real names pins the filter.
  - **A duplicated handler needs one pin each.** Intake classifies
    `IntegrityError` on two insert paths (weak-path INSERT, `_save_item`).
    Deleting the classification from the strong path left the whole suite
    green, because the only pin exercised the weak path's copy. When you
    copy a guard into a second code path, copy its pin too.
  Two more, both found while mutation-checking `feat/issue-28-intake-camera-capture`
  (2026-08-22):
  - **Redundant guards absorb a single-layer mutation.** The "two rapid Take
    photo clicks acquire at most one camera stream" pin passed with the page's
    `if (this.viewfinder) return;` deleted *and* passed with the module's
    `if (starting) return starting;` deleted — each layer alone is sufficient,
    so each mutation alone is invisible. It only failed with **both** removed.
    When a property is defended in depth, mutate every layer at once or the
    pin looks toothless; and say so in the test, or the next reader will
    "simplify" one layer away on the strength of a green suite.
  - **A negative assertion can be satisfied by the not-yet-happened state.**
    "After the retake, assert the advisory is gone (count 0)" passed even
    though the second capture had not yet planned — entering the viewfinder
    clears the advisory, so count 0 held *before* the action completed too.
    Zero-count and absence assertions need a positive wait for the action
    first (here: poll until the second `/plan` call is recorded), otherwise
    they assert the starting state.
  One more, found while reviewing an E2E stub on `feat/cover-picker` (2026-08-25):
  - **A hand-written stub asserts against itself.** An E2E test stubbed the
    picker's `cover-search` endpoint with `page.route(...).fulfill()` — correct
    for keeping the leg off the network — but hand-wrote the fragment body. Its
    "assert the *Current* tile renders" then checked markup **the test itself
    authored**, so deleting `data-testid="current-cover"` from the real template
    would not have failed it. Fixed by rendering the real template through a
    plain Jinja `Environment` with fake *data*: stub the data, never the markup.
    Mutation-checked both ways — red after the rewrite, green before it. The
    general question is this entry's, one layer out: not "which branch does my
    pin land in" but **"whose markup am I asserting on?"**

  One more, found on `feat/scan-audio-signal` (2026-08-30), and it is the
  "redundant guards" trap wearing a different hat:
  - **Two independent detectors for one property absorb each other's
    mutation.** CD detection landed as two complementary arms — an audio tag in
    the title and a `Music CDs` category — whose union covers 6 of 6 observed
    records *because* 4 of the 6 carry both. Deleting the audio arm reddened
    **1** of the six parametrised rows and deleting the category arm reddened
    **1**; only removing both reddened all six. A reviewer reading "5 of 6 still
    green" would reasonably conclude the arm was dead code. The fix is not more
    pins but naming the rows that carry each arm alone — here `kind_of_blue`
    (title only) and `born_in_the_usa` (category only) — and mutating against
    *those* rather than against the set. Redundancy that is the point of the
    design still costs you a mutation check per layer.

  Two more, both found on `feat/issues-42-44-scan-outcome-honesty` (2026-08-27),
  and both about a pin landing one layer away from the change:
  - **A pin that stubs the client cannot see inside the client.** T5 narrowed
    `upcitemdb.lookup`'s `except Exception` so transport failures propagate.
    The two pins the plan specified — the connectivity card renders, the scan
    logs `error` — stubbed `upcitemdb.lookup` itself with a raising function,
    so they exercised the *router's* handler and stayed **green** with the bare
    catch restored. The fix was one pin a layer lower, raising from
    `outbound.fetch` so the real client runs
    (`test_the_card_reaches_it_through_the_real_client`). Both layers are worth
    having: the router pin says the branch renders, only the lower one says the
    branch is reachable. Ask which layer your mutation is *at*, and put one pin
    below it.
  - **A stub can describe a response the real client cannot produce.** A pin
    for "a 429 on the UPC product lookup renders the quota copy" stubbed
    `upcitemdb.lookup` to fire `on_rate_limit()` **and** return a product. No
    real response does both: a 429 is a non-200, so `lookup` returns `None`,
    `search_queries("")` is `[]`, and the router returns on the `not_found`
    branch *above* the state it was supposedly pinning. The test passed, the
    state was unreachable in production, and the plan had specified it. Before
    trusting a stub, ask whether the client could ever return that
    combination — and if the state turns out to be unreachable, that is a bug
    in the code, not a licence to keep the stub.

  One more, found while porting a lint rule on `feat/issue-34-alpine-guard-lint`
  (2026-08-23):
  - **A single-file fixture cannot see per-file state.** The new Alpine guard
    rule's loop read `for root, reach, why in _guard_deref_hits(value)`,
    rebinding `find_violations(root)`'s own parameter — the templates
    *directory* — to a guard-identifier string, so every file processed after
    the first violation died in the `display = path.relative_to(root)`
    fallback. All five new tests and the whole suite stayed green, because
    every synthetic fixture wrote a single `t.html` and on the real tree that
    fallback branch never runs. Only a one-off check over a three-file
    pre-fix tree caught it. If a scanner's fixture writes one file, it pins
    nothing about per-file state — write two, and assert both filenames
    appear in the output.

  One more, found **twice in one run** on `feat/cover-sources-media`
  (2026-08-26) — this one is about how a *plan* specifies the check:
  - **A mutation instruction must name which pin it is expected to break, and
    the pairing has to be checked.** The plan told T2 to mutate `image_url`'s
    default size and "confirm **both** regressions fail". Only one can:
    `IGDB_IMAGE_BASE` is a standalone literal, not derived through the helper,
    so the constant-equality pin is a separate anchor that mutation cannot
    reach. It told T4 to mutate the IGDB gate "to check `igdb_client_id` only
    and confirm the **secret set alone** test fails" — inverted; checking only
    the id is what makes the *id-alone* test fail. Both builders reported the
    discrepancy instead of weakening a test, which is the good outcome, but a
    plan that names the wrong pin invites the bad one: the quickest way to
    make the stated sentence true is to loosen the assertion. Write the
    instruction as "mutate X → expect test Y to fail", one pair per line, and
    for a **compound** guard run one mutation per operand rather than one
    mutation and a claim about both.
  One more, found while mutation-checking `feat/issue-36-scan-enrichment-repair`
  (2026-08-24):
  - **Reverting the implementation can break *collection*, not the test.** The
    fix under check replaced two module globals with a keyed dict *and* added
    the G13 reset for it to `tests/conftest.py`. Reverting only the module
    leaves the autouse fixture doing `monkeypatch.setattr(mod, "_token_cache",
    {})` against an attribute that no longer exists, so every test in the
    session errors at setup and the run tells you nothing about your pin. Pass
    `raising=False` for the duration of the check and restore it after — and
    read the failure you get, because "everything errored" is not the same
    evidence as "my pin failed".
  One more, found while orchestrating `feat/issue-30-browse-columns`
  (2026-08-25):
  - **A passing mutation check does not prove the pin is non-vacuous.** A
    Playwright pin asserted a hidden column with `expect(cell).to_be_hidden()`
    over `for i in range(cells.count())`. Mutating the *behaviour* (deleting
    the cell's `x-show`) turned it red, so the pin looked proven — but
    `to_be_hidden()` and `to_have_count(0)` both **pass on a locator that
    matches nothing**, and the loop body never runs at a count of zero. A
    later typo in the `data-col` selector would have made the whole thing
    green forever, and the mutation check had said nothing about that,
    because it changed what the selector *found*, not whether it found
    anything. Mutate the **selector** as well as the behaviour, or just
    assert `count() > 0` before the loop; the two mutations answer different
    questions.

  Two more, both found while orchestrating `feat/issue-36-scan-media-detection`
  (2026-08-26) — and the first is the actionable half of the "redundant guards"
  bullet above:
  - **If two layers defend one property, one of them must be *disableable* or
    the inner layer has no pin at all.** `_scan_upc` guards a duplicate insert
    twice: a `media_type`-keyed `SELECT` under `BEGIN IMMEDIATE`, and a
    `sqlite3.IntegrityError` catch below it. A test that commits a rival row
    during the lookup window is *always* caught by the outer guard, so the
    catch never runs — deleting the catch outright left the whole suite green.
    Mutating "every layer at once" does not help here either: with both gone
    the route 500s, which is a different assertion. The fix was to extract the
    guard query as a module-level `_find_upc_row()` so a test can make its
    first call miss, exactly as `items._find_duplicate_item` is patched by
    `TestIntegrityErrorGuard`. **Inline SQL inside the guarded block is what
    made the inner layer untestable** — if you write a guard you also intend to
    back up with a catch, give the guard a name.
  - **The hand-written-stub trap again, in an E2E test this time.** New
    Playwright tests asserted that a scan card exposes `data-scan-authors` —
    against a card the test itself had written as a module constant. Removing
    the attribute from the real `fragments/scan_result.html` left all 14 green.
    Fixed the same way as the `feat/cover-picker` instance: render the real
    template through a plain Jinja `Environment` with fake *data*. That it
    recurred four months later, in a different harness, against a different
    template, is the argument for the rule — **the question is never "is my
    fixture realistic", it is "who wrote the markup I am asserting on".**

  One more, found while orchestrating `feat/issue-47-quota-429-stall`
  (2026-08-26) — this one is about the *restore*, not the mutation:
  - **`git checkout <file>` is the wrong way back when the fix is not committed
    yet.** The plan spelled the recipe out as "mutate, run, then `git checkout
    app/services/outbound.py`" — correct only against a *committed* fix. Run
    while the fix is still an uncommitted working-tree change, that command
    restores the file from `HEAD`, which is the branch point, so it silently
    deletes the very work the pins were written for. Nothing fails: the suite
    goes green again, because the tests were reverted or not, and the next
    thing you notice is a `grep` for your own change coming back empty. Either
    commit the fix first and let `git checkout` mean what the recipe assumes,
    or `cp` the fixed file aside before the first mutation and restore from
    that copy. A plan that writes the recipe should say which.
    **It happened again on `feat/alpine-component-load-failure` (2026-09-06),
    to an orchestrator that had read this bullet the same session.** T3's
    mutation check moved `base.html`'s Alpine tag, and the restore was
    `git checkout -- shelf/app/templates/base.html` — which took the whole
    `<head>` comment that task had just written, because the comment was
    working-tree-only. The lint stayed green either way, so nothing announced
    it; it was noticed by eye in the next diff. Like **G63**, this rule
    survives being known and does not survive being convenient, and for the
    same reason: `git checkout` is the shorter command. **The habit with a
    default is `cp <file> /tmp/<file>.bak` before the first mutation, every
    time** — correct whether or not the fix is committed, so there is no
    judgement call left to get wrong. In the same session the *committed* case
    (T2's guard file) and the *uncommitted* case (T3's template) sat one task
    apart, which is exactly the discrimination not worth making under pressure.
    **Third time, `feat/feature-profiles-wizard` T2 (2026-09-29)** — the
    orchestrator had made the `cp` backup and still reached for `git checkout`
    to restore, wiping the uncommitted handler; the backup is what saved it.
    Restore with the same tool you backed up with.
  - **A scripted mutation that anchors on a non-unique line mutates the wrong
    function.** The same run's first two attempts moved `apply_profile` "to
    just before `token = create_token(`" with a first-match (then last-match)
    string replace — and `auth_routes.py` has that line in the login route and
    a later route too. The result looked like a real finding (six pins red, the
    rows missing) and was a mutation of a different handler. Assert the anchor
    occurs once (`assert s.count(anchor) == 1`) before replacing, and read the
    mutated diff before reading the test output.

  One more, found while orchestrating `feat/issue-50-blank-scan-toast`
  (2026-08-28) — the "fallback branch absorbs it" bullet again, but the
  absorbing thing is the **weakness of the assertion**, not a code path:
  - **Assert what the output SAYS, not that it is non-empty.** The plan's pin
    was "every one of the 15 scan statuses toasts non-empty text", and its
    mutation instruction was "delete `data-scan-error` → the `error` row must
    fail". It does not. With no `[data-scan-error]` the reader falls back to
    `label + title`; the error arm declares no `data-scan-title`, and the
    badge's `{% else %}` renders the status literal, so the toast reads
    `'Error'` — non-empty, correctly typed `warning`, pin green, message
    (`'Invalid ISBN'`) silently gone. A non-emptiness assertion can only catch
    the *loudest* instance of a "says less than it should" defect; the quiet
    instances are exactly the ones that ship. The fix was a required-substring
    per status (`_TOAST_MUST_CONTAIN`), after which all three attribute
    deletions redden. Generalises past toasts: whenever the defect class is
    **degradation** rather than absence, an emptiness/count/truthiness check is
    the wrong shape of assertion, because the degraded output is still present.

  Three more, all found on `feat/scan-hardware-residual` (2026-09-01), and all
  about a pin whose *expectation* is the problem rather than its subject:
  - **A pin that computes its expectation from the implementation asserts
    nothing.** A stored-title pin was written
    `assert row["title"] == upcitemdb.search_queries(title)[0]` because the
    plan's literal turned out to be wrong (`clean_title` strips the bare word
    `DVD` as retail noise from *anywhere* in a title, so
    `PlayStation 5 Wireless Headset DVD` files without its tag, while `CD` and
    `CD-ROM` keep theirs). It passes, and it would keep passing if the ladder
    changed underneath it — it says "the row holds whatever `search_queries`
    returns", which is the code restated. Write the literal, and if you do not
    know the literal, go and measure it. This is the entry's "whose markup am
    I asserting on?" one layer out: **whose value is the expectation?**
  - **A parametrise list built by introspection can silently match nothing.**
    A structural pin enumerated every module-level `*_MARKERS` table in
    `detect` by `vars()` so a future table is covered without editing the
    test. A rename — or a typo in the suffix — makes the list empty, and an
    empty parametrise list is a green test that ran zero cases. Pair every
    discovery-driven list with a companion assertion that it is non-empty and
    contains the names you expect to be there.
  - **A multi-signal mutation claim needs a probe, because `assert` aborts.**
    The plan required a row to go red "on `igdb_calls`, the spy, **and** the
    stored `media_type` — not only on one assertion". A class run cannot show
    that: the first failing `assert` ends the function and the rest never
    execute. Confirm it with a throwaway test that *prints* every signal under
    the mutation instead of asserting, then delete it. Otherwise "red on N
    assertions" is a claim nobody checked.

  Two more, both found on `feat/signing-key-keyfile` (2026-09-03), and both
  about the *pin* rather than the code under it:
  - **`assert` aborts, so the order of assertions inside one pin decides what
    the mutation teaches you.** The webhook-redaction pin asserted
    `"ConnectError" in message` before the three secret-absence assertions.
    Reverting `type(e).__name__` back to `e` leaks the whole URL *and* drops
    the class name, so the test does go red — on the missing class name, three
    lines above the leak. The failure output then reads like a cosmetic
    problem, and the obvious "fix" is to log the class name beside `e`, which
    keeps the leak and turns the suite green. **Put the assertion that carries
    the consequence first.** In a redaction pin that means the negative
    assertions — what must *not* be in the output — before the positive ones
    that say it is still useful. Reordered, the same mutation fails on
    `PATHSECRETabc not in message`, which nobody can misread. The
    corollary sits beside the multi-signal item above: that one is about
    assertions the abort never reaches, this one is about which one it reaches
    *first*.
  - **A stateless patch cannot stand in for a function called twice in one
    flow for two different jobs.** `get_secret_key` calls `_read_keyfile` once
    to ask "is there a usable key file?" and again to verify what it just
    wrote. A pin for the verify-mismatch branch patched it with
    `lambda name: KEY + "x"` — which also answers the *first* call, so the
    accessor took the key-file path, the relocation never ran, and the test
    asserted against a state the code had not entered. The patch has to be
    stateful (count the calls, answer `None` then the corrupted value). Before
    patching a helper for one branch, grep how many times the flow calls it:
    this is the entry's "which branch does your pin land in" moved one call
    earlier, into the stub itself.

  Two more, both found while proving the class waiters on
  `feat/e2e-wait-discipline` (2026-09-06), and both about the **instrument**
  rather than the pin:
  - **`expect()` auto-retries, so it rescues the broken shape.** Proving a
    Playwright waiter real means measuring what is true *at the instant the
    waiter returns*. Every `expect(...)` assertion polls to its own deadline,
    so a probe written with one reports green against the broken waiter and
    tells you nothing — the retry did the waiting the waiter failed to do. Read
    the DOM, the URL or the DB **directly** at that instant; keep `expect()` in
    the shipped test, where the retry is a feature, and out of the mutation
    check, where it is a blindfold. Measured at class D: read through
    `expect()`, both shapes green; read `#item-grid` directly, the old shape
    returns in 10 ms with the pre-swap grid.
  - **Induce the latency on the side of the race you are testing.** The obvious
    knob — a `page.route` handler that sleeps before continuing — delays the
    **response**, and the request is already in flight by then, so
    `wait_for_load_state("networkidle")` observes it and waits. That leaves the
    broken shape **green** and looks like a passing proof. The defect was about
    the **issuance** ("the request the click starts may not have been issued
    yet"), so the delay has to go there: wrap `window.fetch` *and*
    `XMLHttpRequest.send` in an init script. Class C read green under the
    response delay (1.548 s, correct result) and red under the issuance delay
    (29 ms, wrong result) — same site, same test, opposite verdicts. Ask which
    edge of the race your instrument actually moves.
  - A corollary worth stating once: **an assertion that cannot fail cannot be
    mutation-checked at all.** The post-delete tail of `test_item_delete`
    (removed 2026-12-24) was an `if/else` whose branches were `assert True` and
    `assert body.inner_text() != ""`. No waiter, however broken, reddened it.
    `make check-tests` now refuses both lines in `tests/e2e/`. If
    a mutation check comes back green, read the assertion before you trust the
    code — it may not be asserting anything.

  Two more, both from issue #125 plan 2 (2026-09-16), where one boolean became
  a three-state partition:
  - **Seed every state, or the old arithmetic still adds up.** The series page
    printed `items − owned` as "wishlisted". With only an owned and a
    wishlisted row seeded, that subtraction equals the true wishlist count, so
    the pin passed against the reverted template. It went red only once a
    *neither* row joined the series (`377ae3e`). When a derivation is replaced
    by a direct count, seed the state the derivation miscounts.
  - **A later key can overwrite the mutation.** The edit route's restored
    `wishlisted = (owned == 0)` derivation ran *before* the `wishlisted` key in
    the same loop, so every planned pin (all of which posted `wishlisted`)
    stayed green. The pin that reddens it posts `owned` alone (`85fec05`).
    When a mutation restores a derived value, ask whether anything later in
    the request writes the same field.
  - **A fallback key catches what the new key was meant to.** The CSV importer
    has a title+authors+media fallback for rows with no ISBN. A UPC dedup key
    added in front of it (`e53ba56`, 2026-09-29) was pinned by "re-import the
    same file, expect every row skipped" — which stays green with the UPC arm
    deleted, because the identical titles fall through to the fallback and
    match anyway. The pins that red are the ones where the title differs: a
    disc scanned under another name, a trashed twin, an in-file duplicate with
    an edited title. When you add a key ahead of a fallback, seed a row the
    fallback cannot match.

  **A mutation proves only the line the test executes.** Before reverting a
  line to watch a test go red, confirm the walk actually reaches it — the same
  feature often has two entry points. At #165 T13 an unwrapped
  `htmx.ajax('GET', '/api/search?…')` in `browse.js` left the prefixed E2E
  run green: the search box submits through its own `hx-get` attribute, and
  `browse.js:286` runs only on filter-state restore. Mutating the
  `store.js` data fetch, which Store Mode calls on every load, went red at
  once. A green mutation is either a dead pin or a dead line; find out which
  before choosing another target.
- **Evidence:** `ce1003c`, `8ba5853`, `10caf32` (2026-08-21, issue #27). The
  queue's requeue-filter and head-of-line pins were mutation-checked the same
  way and did fail correctly (`[1,2,3,4] == [1]`, `[20.0] == [5.0]`).
  `dedaa87` and `51745df` (2026-09-03, plan `signing-key-keyfile`) are two of
  the additions above — the first caught in orchestrator review of a subagent's
  diff, the second while writing the pin. The instrument pair is from
  `feat/e2e-wait-discipline` (2026-09-06); raw output in that plan's probes
  folder, and **G83** is the rule they were proving.
- **Verify:** judgement, not a grep — this one cannot be linted. When
  reviewing such a test, ask what implementation change would make it fail.
- **Anchor the expected value outside the code under test.** A pin that
  compares a file against the file's own earlier state passes on a writer that
  rewrote it in an earlier step of the same test. `test_compile_writes_only_the_mo`
  (weblate T1, `25fe62d`, 2026-11-28) first read its "before" bytes after a
  `compile_all()` that, on the old writer, had already rewritten the `.po`;
  the second rewrite matched because `PO-Revision-Date` has minute granularity,
  so the pin passed on the broken shape. Building the expected bytes from the
  committed fixture made it fail there.
- **Status:** documented. Not a lint candidate.

## G32 — When putting a Jinja expression inside an `hx-*` attribute

- **Rule:** Avoid `[` and `]` in the Jinja. `scripts/check_alpine_csp.py`
  scans **raw template text**, Jinja and all, and its htmx rule flags
  `hx-trigger="...["` as an event filter (which htmx would compile with
  `new Function`, blocked by the CSP). A server-side subscript such as
  `{{ (1500, 3000)[attempt] }}` therefore trips the tripwire even though
  htmx only ever sees the rendered number. Use a conditional
  (`{% set delay_ms = 1500 if attempt == 0 else 3000 %}`) instead.
- **Why:** the lint is right to be blunt — it cannot parse Jinja without
  rendering it — but the failure names an htmx construct that is not in the
  file, so it reads as a false alarm and invites weakening the tripwire
  rather than rewriting one line of template.
- **Evidence:** `bcdf799` (2026-08-21, issue #27 — `fragments/cover_thumb.html`
  computing its poll delay).
- **Verify:** `make check-alpine` (already in `make checks-fast`).
- **Status:** linted — `make check-alpine`.

## G33 — When a background worker or lifespan task is the feature

- **Rule:** Test drive it with the worker actually **running** before calling
  the work done. The unit suite mocks it and the E2E suite disables it
  (`SHELF_DISABLE_COVER_ENRICH=1`), so a green gate says nothing about whether
  the background half works. Boot a real server against a temp `DATA_DIR`
  with the gate env var **unset**, and drive it in a browser.
- **Why:** every gate this repo has is deliberately blind here, and that is
  the correct design for the gates — offline, deterministic tests must not
  depend on a live worker or a live network. The blindness is the price, and
  the only way to pay it back is one manual pass. The issue-27 queue shipped
  with 1149 unit + 82 e2e green; a 15-minute live pass then found a
  data-corrupting bug (see G29) and a 500 within the first three interactions.
  Both were in *adjacent, pre-existing* code the branch never touched, which
  is exactly the region no task-scoped test was ever going to cover.
- **What the pass should cover, at minimum:** the worker draining for real
  against the live upstream; the throttle actually pacing (read the request
  timestamps in the log, do not assume); a restart, to exercise any startup
  requeue; and the *adjacent* admin/bulk paths that touch the same rows, with
  adversarial data — for cover work that means authorless, ISBN-less non-book
  rows titled after famous books.
- **Evidence:** issue-27 live QA (2026-08-21), written up in
  `.devdocs/archive/completed/qa-issue-27-outbound-queue.md`; fixes in `39b4e9f`.
- **Verify:** judgement, not a grep — but the gate env vars that hide
  background work are findable:

```bash
grep -rn "SHELF_DISABLE_COVER_ENRICH" tests/ app/
# every hit is a place the automated suites are deliberately blind
```

- **Status:** documented. Not a lint candidate.

## G34 — When an E2E test asserts against a list built from the whole table

(Formerly "…membership in a capped or sampled list". Widened 2026-09-09 — the
second face below is not capped or sampled at all, and a reader whose page has
no cap would not have found this entry under the old title.)

- **Rule:** `live_server` is session-scoped (`tests/e2e/conftest.py`) and
  `make test-e2e` runs serially, so every row every earlier file seeded is
  still in the database when your file runs. A "my seeded title appears in
  the strip / the top N" assertion is only valid if the title is *guaranteed*
  to sort inside the cap. Seed a title that sorts first under the list's
  collation (`"000 …"` for `COLLATE NOCASE` — nothing else in the suite
  starts with `0`), or assert a cap-independent property instead: the absence
  of a row that should never match, or a count regex rather than a number.
- **Why:** the pin passes today by accident of how many rows earlier files
  happened to leave behind, and goes red the day an unrelated file adds a few
  alphabetically-early titles — which reads as a feature regression in code
  nobody touched. Same family as G31: a test that looks like coverage and
  defends nothing (or defends the wrong thing).
- **Second face, and the sharper one: a page whose entire content is an
  unfiltered query over the table.** The cover review queue (`/cover-review`)
  selects every cover-less item with no media-type filter *by design*, so on
  the session-scoped `live_server` it renders every cover-less row that any
  earlier E2E file happened to leave behind. There is no cap to sort inside
  and no sampling to defeat: the remedy above does not apply. Measured
  2026-09-09 while writing `tests/e2e/test_cover_review.py` — the queue's
  "3 of 3" premise broke because `test_component_load_guard.py`'s "Guard
  Control Item" is cover-less and outranked the seeded rows in the queue's
  newest-first order. **Use the function-scoped `server_factory` instead**
  (the pattern in `tests/e2e/test_stats.py`), which gives the test a genuinely
  empty database. The general rule: the more *inclusive* the page's query, the
  less usable the shared server is — a page that shows everything cannot be
  driven against a database that holds everything.
- **Third face: a bulk *write* over an inclusive scope.** An E2E test that
  presses a bulk action scoped to "every row" — `/labels`'s Assign with scope
  **Every copy** — writes to every bare row any earlier file seeded, so its
  result count is not the test's to assert, and it changes state other tests
  may later read. Scope the action to something the test owns (a location it
  created), and assert the exact count. Found in `feat/copy-labels` T9
  (`ed7d039`, 2026-10-20): the first draft asserted `count >= 2` because the
  real number depended on run order. Met again in `feat/release-radar` T10
  (`5ed088e`, 2026-10-22): **Watch all complete series** has no scope to
  narrow — it watches every `hc_missing = 0` series on the server — so the
  test snapshots the watch ids before it presses the button and deletes every
  newer one in cleanup. When the action cannot be scoped, own its blast
  radius instead.
- **Fourth face: a parametrized test that seeds an identifier.** The
  desktop/mobile `context_kwargs` variants run against the same server, so
  two variants seeding one ISBN collide on the second with
  `UNIQUE constraint failed: items.isbn, items.media_type`. Key the seeded
  ISBN (and any other unique field) on the variant's label. Hit in
  `feat/issue-194-scan-submit-button` T1 (`d39ea14`, 2026-11-23).
- **Evidence:** caught on paper by the issue-31 `/plan-review` (R2,
  2026-08-21). The plan's `E2E Unassigned Book` already had at least eight
  earlier-sorting seriesless titles ahead of it (`1984`, `Book To Delete`,
  `Bulk Target`, `Clearable Novel`, `CSP Probe Book`, `Disband Vol 1/2`,
  `Dune`) against a 12-cover cap, plus an unknown number of UI-created rows.
  Shipped as `000 E2E Unassigned Book` plus a
  `r"\d+ books? with no series"` count regex (`009bf27`). **Measured after
  the fact by instrumenting the test over a full serial run: the server held
  184 seriesless books by the time `test_series.py` ran** — against a cap of
  12. The review estimated "at least eight" earlier-sorting titles and was
  low by an order of magnitude; the original assertion would have been red on
  its first run, not merely fragile later. Prefer measuring the depth over
  estimating it.
- **Verify:** the two facts the rule rests on still hold:

```bash
grep -n 'scope="session"' tests/e2e/conftest.py   # the server fixture is still session-scoped
grep -n "^test-e2e" -A1 Makefile                  # still serial (no -n)
```

- **Status:** documented. Not a lint candidate — which list is capped is a
  judgement call, not a grep.
- **Under `make test-e2e-par`** (2026-12-02) each worker has its own session
  server, so "earlier files" means the files that worker ran before yours, and
  that set changes from run to run. The rule above still holds. And a file that
  reads or wipes the whole library must bring its own server, as
  `tests/e2e/test_archive.py` does: before it did, it failed 2 of 2 parallel runs.

## G35 — When giving an `<input type="number">` a `step` other than `any`

- **Rule:** Use `step="any"` unless you can name the fixed grid every stored
  value will ever sit on. A numeric input's **step base is its `value` content
  attribute** when `min` is absent — not zero — so `step` constrains *edits
  relative to the value already in the row*, and the constraint blocks
  submission of the **whole form**, silently, with no server-side signal.
- **Why:** the failure is invisible from both ends. Server-side coercion
  (`float(val)`, no rounding or range check) happily stores any value a sync
  path writes, and a TestClient POST bypasses constraint validation entirely —
  so every unit gate stays green while a real browser refuses to save the form.
  The value-attribute step base also makes the trap *look* absent in casual
  testing: a stored `2.25` renders as `value="2.25"` and is perfectly valid on
  load; only editing it to something off the 2.25 + 0.5k grid breaks. That is
  the common case, not the exotic one — correcting a novella to `2.5` under
  `step="0.5"` is exactly what fails.
- **Corollary for the pin:** an E2E test of this must edit to a value **off
  the stored value's grid**. A test that edits `2.25` → `4.25` passes under
  `step="0.5"` (4.25 *is* on the 2.25 + 0.5k grid) and defends nothing — the
  G31 mutation check is what catches that.
- **Evidence:** `74e6cd8` / `fab8e05` (2026-08-22, item-detail-hidden-fields
  T4/T5). The design plan first settled `step="0.5"` for `series_position`;
  the impl plan substituted `any`, the Codex review escalated the conflict
  (R1), and implementation then measured the actual mechanism in Chromium and
  corrected the stated rationale in both plans. The first draft of the browser
  pin passed under the mutated `step="0.5"` for exactly the grid reason above.
- **`min` pins the base.** An explicit `min` overrides the value attribute as
  the step base, which makes the grid predictable again — that is why the two
  other numeric inputs in the app are fine: `manual_value` is
  `step="0.01" min="0"` (`item_edit.html:84`) and `lending_overdue_days` is
  `step="1" min="0"` (`settings.html:206`). So the rule in practice: `any`, or
  a `step` **with** a `min`. Never a bare `step`.
- **Verify:** every `step` in a template is `any`, or is paired with a `min`
  on the same element. Any hit below needs a look:

```bash
# item_edit.html's field() macro is excluded: its own step="" default and
# its {% if step %} render are plumbing, not call sites.
grep -rn 'step="' app/templates/ | grep -v 'step="any"' | grep -v 'min=' \
  | grep -vE 'macro field|\{\{ step \}\}'
```

- **Sibling trap — `inputmode` on a field that takes letters.** The series
  number left `type="number"` for `type="text"` in #206 (`44a`, `3.6-8`).
  Giving it `inputmode="decimal"` or `"numeric"` would bring up a phone
  keypad with no letters and no hyphen, so the values the field exists to
  accept could not be typed. Playwright's `fill()` bypasses the keyboard, so
  no test sees it. A numeric `inputmode` belongs only on a digits-only field
  (`store.html`, `intake.html`, `music.html`, `scan_result.html`). Evidence:
  plan-triage codex-R1, `abc14b63` (2026-11-28).
- **Status:** documented. Since `abc14b63` no `series_position` input is
  `type="number"`; the `manual_value` and `lending_overdue_days` pins above
  still apply.

## G36 — When a test asserts a form field round-trips

- **Rule:** Submit **what the form actually rendered**, not a hand-picked
  subset of fields. Scrape the value out of the rendered HTML and post that
  back. A POST carrying only the field you changed never exercises the other
  fields at all, so it passes identically against a template that renders them
  wrong.
- **Why:** the whole class of "the form blanks a value and the save writes the
  blank back as NULL" bugs lives in the gap between what the template renders
  and what the browser submits. `update_item` skips any key absent from the
  form (`form.get(key)` is `None` → untouched) and maps `""` → NULL — so
  posting `{"title": …}` alone leaves the column alone whether or not the
  input was blanked, while a real browser submits every named input in the
  form, blank included. The subset-POST test reads as a round-trip pin and
  defends nothing.
- **Evidence:** `74e6cd8` (2026-08-22, item-detail-hidden-fields T4). The
  `field()` macro rendered `value="{{ value or '' }}"`, blanking a stored `0`
  so any later save wrote NULL over it (Codex review R7). The pin's first
  draft posted only `title` and passed against the unfixed macro; rewritten to
  re-post the value the form rendered, it fails against it. Same family as
  G31 — verify the pin against the broken code before trusting it.
- **A cheaper sibling worth remembering:** counting a *name* to prove "exactly
  one card/row" also over-counts. A single `/series` card repeats its series
  name four times (heading, rename input, two action forms); count a
  structural marker (`data-testid="series-card"`) instead. Found the same day
  (`b2cdb12`).
- **Verify:** this one is a judgement call about a *specific* pin, so the
  check is the G31 procedure rather than a grep — break the thing the test
  claims to defend and confirm the test goes red. For the round-trip pins that
  exist today:

```bash
# The field() macro's blanking bug, restored: a stored 0 renders as "".
sed -i 's/value="{{ value or .. }}"/value="{{ value if value is not none else \x27\x27 }}"/' \
    app/templates/fragments/field.html   # inspect first; path may have moved
python -m pytest tests/test_items.py -k round_trip -q   # must FAIL; then revert
```

  A pin that still passes is posting a subset of the form. Count structural
  markers, not names: `grep -c 'data-testid="series-card"'` beats counting a
  series title.
- **Status:** documented — judgement, not mechanisable, but the Verify above
  makes it checkable.
- **A form-scraping regex is an attribute-order contract (Hardcover sync v2,
  `03525f32`, 2026-12-11).** `tests/test_items.py::_rendered_form` needs
  `type`, `id` and `name` in a fixed order; an attribute inserted after
  `type` (`inputmode`) made the field silently drop out of the G36 post.
  Add a new attribute after `value`/`placeholder`, and re-run a round-trip
  pin to see the field is still posted.

## G37 — When patching a symbol the code imports *inside* a function

- **Rule:** Patch it on the module that **defines** it, not the module that
  uses it. `confirm_books` does `from app.routers.items import
  _enrich_import_covers` at call time, so `monkeypatch.setattr(app.routers.intake,
  "_enrich_import_covers", ...)` sets an attribute nothing ever reads — the
  deferred import re-resolves `app.routers.items._enrich_import_covers` on
  every call and gets the real one.
- **Why:** the failure is silent and inverted: the test passes, the mock
  records nothing, and the assertion you thought was the point
  (`assert_called_once_with(...)`) is never reached — or worse, a
  "was not called" assertion passes for the wrong reason. This repo uses the
  in-function import deliberately to break import cycles, so the pattern is
  spreading: `store.py:92` (`_lookup_metadata`/`_save_item`),
  `intake.py` (the same two, plus `_enrich_import_covers`),
  `items.py::_fetch_preview_cover` (`outbound`). Every one of them is a
  wrong-patch-target waiting to happen. Module-level imports have the mirror
  trap and the opposite fix — there the *using* module holds its own
  reference, so that is what must be patched.
  The same holds in reverse when an F401 says that module-level import is
  unused: a test may still patch through it (`app.routers.items.openlibrary`
  was read only by five `patch(...)` strings). Before deleting one, grep
  `tests/` for `<module>.<name>`; if found, retarget the patch to the
  defining module, never `# noqa` the import (`f355b72`, 2026-11-13).
  **Proving a module-object call with a mutation needs the module imported
  first.** A module that is itself imported lazily (`items_film_scan`,
  `items_music_scan`, pulled in by `_scan_upc`'s deferred import) binds a
  module-level `from items_common import _find_upc_row` at its first import —
  and if that import happens inside the patched test, it binds the *fake* and
  the mutation stays green. Run the guarding test after another test has
  scanned (whole file, `-n 8`), and make the mutation at module level: a
  from-import inside the function re-resolves per call and also stays green
  (`de3f5c3a`, 2026-12-05, #252 T4).
- **Evidence:** called out in the `intake-covers` plan review (Codex R2) and
  written into the plan's test text before it could bite; the same reasoning
  drove the `_lookup_metadata` patches in
  `tests/test_intake.py::TestConfirmWithIsbn` (`2061862`, 2026-08-22).
- **Verify:** every in-function import is a candidate — list them, then check
  that any test patching one of those names targets the defining module:

```bash
grep -rn "^\s\+from app\.\(routers\|services\)\." app/ --include='*.py'
grep -rn "setattr(.*_enrich_import_covers\|setattr(.*_lookup_metadata\|setattr(.*_save_item" tests/
```

  (the second grep's hits must resolve to the module that **defines** the
  helper, never to `app.routers.intake` / `app.routers.store`. The defining
  module moved when the item routes were split: `_lookup_metadata` and
  `_save_item` now live in `app/routers/items_common.py`, and as of 2026-08-30
  all six hits patch them through the `items_common` alias — re-read the import
  block before trusting a grep for any one alias name. The alias in this note
  has already gone stale once, from `items_router`.)
- **Status:** documented.

## G38 — When a camera viewfinder has more than one way to leave or restart it

- **Rule:** Funnel every exit through **one idempotent teardown** — Capture,
  Cancel, choosing a different file, starting analysis, resetting the page.
  While the viewfinder is open or starting, disable or hide every control
  that acts on the *previous* input. Guard re-entry at both layers: the page
  method early-returns when it is already open, and the capture module
  serializes overlapping `start()`s behind a single in-flight promise rather
  than overwriting its stream handle.
- **Why:** a visible Cancel button is not the only exit. Replace and
  read/analyze controls stay live around the viewfinder unless you disable
  them, so the user can hand the old file to a minute-long analysis while the
  camera LED is still on; and two starts can overwrite the singleton handle,
  stranding a track nothing can stop. Nothing throws — the UI advances and the
  camera simply stays lit.
- **Evidence:** caught on paper by `/plan-review` (issue-28 R2/R5,
  2026-08-22) before the code existed: the proposed state machine stopped the
  stream on grab, Cancel and reset only, so low-res → **Take another photo** →
  **Read Photo** analyzed the old file with the camera running. Landed as
  `closeViewfinder()` plus `:disabled="viewfinder"` in `939484f` and the
  module's `starting` handle in `767ba13`. R5 is the same class one layer
  down: a `start()` that swallows a post-`getUserMedia` failure (`await
  video.play().catch(() => {})`) reports success and leaves the acquired
  tracks running behind a viewfinder the page then closes.
- **The exit that comes before the stream.** Cancel can be pressed while the
  browser is still asking for permission. Then there is no stream to stop yet,
  and a teardown that only ends the current stream does nothing: the late stream
  is attached behind a closed viewfinder. So `stop()` must cancel the start in
  flight, each start must own its own stream, and a cancelled start must resolve
  `false` instead of rejecting, or its page's `catch` closes the newer camera.
  Reproduced on 2026-12-24 for every camera in Shelf, on both decoders: the
  track stayed live after Cancel, and on Scan with ZXing the hidden camera
  posted a barcode to `/api/scan`. Fixed in `a2ceccd5` (Photo Intake), `9db2f3f2`
  (`scanner-engine.js`) and `938ab21e` (the pages).
- **Verify:** the three lifecycle pins and the cancel tests must be green — and
  see G31 on mutating **both** re-entry guards, not one:

```bash
python -m pytest tests/e2e/test_intake.py -m e2e -q \
  -k 'read_photo_unavailable or repeated_take_photo or play_failure'
python -m pytest tests/e2e/test_camera_cancel.py -m e2e -q
```

- **Status:** documented. Not a lint candidate — it is a state-machine rule,
  not a grep.

## G39 — When replaceable client input launches asynchronous work

- **Rule:** Stamp each selection with a monotonic generation and pass it into
  the async work. Every continuation must prove it still owns the current
  generation **after each await** before writing shared state — including the
  busy flag it would otherwise clear. Bump the generation on reset too.
- **Why:** resetting state *before* each request does not serialize requests.
  The user replaces a file while the first request is in flight, the older
  response lands last, and it attaches its own dimensions, plan and crop
  rectangles to the newer file — so the app crops and uploads the **wrong
  pixels** under the right filename, silently. A stale continuation clearing
  `planning`/`loading` is the same bug in miniature: it re-enables the action
  button while the current request is still running.
- **Evidence:** latent on `main` in `static/js/intake.js`'s `planPhoto()`,
  which had two awaits and no identity check; found by `/plan-review`
  (issue-28 R3, 2026-08-22) because that plan *added* explicit rapid-replace
  affordances (Retake, Choose another) to the same path. Fixed with
  `photoGeneration` in `939484f`; the pin fails correctly when the comparison
  is removed.
- **Verify:** the ordering pin must be green (it delays photo A's `/plan`
  response in-page, chooses photo B, and asserts B's verdict and B's bytes
  survive A's late reply):

```bash
python -m pytest tests/e2e/test_intake.py -m e2e -k latest_photo_plan_wins -q
```

- **Status:** documented — **deliberately not linted.** The mechanical form of
  this check (flag `async` component methods that write `this.` state after a
  second `await` without an identity guard) fires on every correct
  fire-and-forget handler too. A lint with that false-positive rate gets
  suppressed or ignored, which is worse than none: it converts a real trap
  into noise people have learned to skip. Judgement stays judgement.

## G40 — When an E2E test asserts on the *bytes* a browser uploaded

- **Rule:** Playwright's `route.request.post_data_buffer` **elides the payload
  of a file-backed multipart part.** The recorded body carries the boundary,
  the `Content-Disposition` with the real `filename=`, the `Content-Type` —
  and then zero bytes. Only parts built in the page (a `Blob` from
  `canvas.toBlob`, a synthesized `File`) are inlined. So assert filenames and
  absences from the recorded body, and get the *sizes* from the browser: an
  `add_init_script` that wraps `window.fetch` and records
  `opts.body.getAll('<field>').map(p => ({name: p.name, size: p.size, type:
  p.type}))` onto a `window.__…` global, read back with `page.evaluate`.
- **Why:** the failure mode is inverted and quiet. `assert FIXTURE.read_bytes()
  in body` fails against *correct* code, which reads as a product bug and
  invites "fixing" the product; and the reflex repair — fall back to
  `assert b"fixture.jpg" in body` — silently downgrades a byte-identity claim
  to a filename claim that a re-encode under the same name would still pass.
  The in-page recorder is also the better assertion on its own terms: it is
  the browser's own view of what it is about to send, so it states the
  contract rather than an artifact of the recording.
- **Evidence:** `a6a6842` (2026-08-23, issue-32 T4). The plan specified
  `assert FIXTURE_PHOTO.read_bytes() in body` for "an in-cap photo uploads
  unchanged"; it failed against working code with an empty part in the body.
  The pre-existing `test_latest_photo_plan_wins` had asserted only
  `b"eleven_books.jpg" in uploads[-1]` since 2026-08-22 — the workaround was
  already in the file, undocumented, and the plan read it as style. Replaced
  with `_record_upload_parts()` pinning `{name, size, type}` exactly; the
  "force `shrink = true`" mutation fails on it, which the filename check
  would have survived.
- **Verify:** any e2e assertion about upload *content* must read
  `window.__uploadParts` (or an equivalent in-page recorder), not the routed
  request body:

```bash
grep -rn "post_data_buffer" tests/e2e/
# every hit may assert filenames/absence only; byte or size claims must come
# from the page
```

- **Status:** documented. Not a lint candidate — it is a judgement about what
  a given assertion actually proves.

## G42 — When an E2E test measures the geometry of Alpine-rendered content

- **Rule:** `expect(locator).to_have_count(n)` is **not** enough to measure an
  element. Alpine regions gated by `x-show` + `x-cloak` are *attached* — and
  therefore counted — a tick before the container stops being `display: none`,
  and every `getBoundingClientRect()` in that window returns **zeros**. Wait
  for the painted state positively first: `expect(<a control inside
  it>).to_be_visible()`, then measure.
- **Why:** it fails as a plausible *measurement* rather than as a missing
  element, so the assertion message blames the layout. Three geometry tests
  failed with all-zero rects and read exactly like a broken flex row; the
  markup was correct. Counting is an attachment check, visibility is a paint
  check, and only the second one licenses a rect.
- **Evidence:** `0bb2f6f` (2026-08-23, issue #33 T3). `intake.html`'s review
  card is `x-show="books.length > 0" x-cloak`; `to_have_count(2)` on
  `[data-testid=intake-row]` resolved while `[x-cloak]{display:none!important}`
  still applied. `_analyze_long` in `tests/e2e/test_intake.py` now waits for
  the first Title input to be visible before any `page.evaluate` of rects.
- **Verify:** judgement. When reviewing a geometry assertion, ask what proved
  the element was *painted*, not just present — and note that a rect of
  exactly 0 is the signature, not a coincidence.
- **Status:** documented. Not a lint candidate — related to G21 (both are
  E2E waiting traps) but distinct: G21 is about *how* to wait, this is about
  *whether you waited at all*.

## G43 — When authoring a responsive row: choosing the seam, and ordering the classes

*(absorbed G41, 2026-08-24 — same trigger, same gate.)*

- **Rule (the seam):** Pick the breakpoint from **the width at which the wide
  layout actually fits** — the sum of the row's fixed-width children plus gaps
  — not from the breakpoint that reads nicest. A `min-w-0` column shrinks to
  nothing rather than wrapping, so too low a seam crushes content instead of
  overflowing, and nothing looks broken enough to notice.
- **Rule (the classes):** Never put `basis-*` and `flex-*` of the **same
  variant** on one element. Tailwind emits `.basis-*` *after* `.flex-*` within
  each variant block, so `sm:flex-1` loses to `sm:basis-auto` regardless of the
  order you write them in. Different variants are fine and idiomatic —
  `basis-full sm:flex-1` is the intended pairing.
- **Rule (the budget):** When you do the seam arithmetic, count a
  **content-derived** width — a `<select>` sized by its longest `<option>`, a
  badge, a bare `<input type="file">`, any un-widthed text — as a *variable*,
  not as a constant. Those measure differently under a different default
  sans-serif, so a budget containing them is only true on the machine that
  measured it. Either declare the width (`w-48`, `w-full`) so the budget is
  real, or leave the element enough slack that the drift cannot reach the
  floor. **A geometry floor that clears locally by single-digit pixels is not
  passing — it is untested.**
- **Why:** both failures are silent at every gate that existed before. Unit
  tests never lay anything out; a Playwright test at the default 1280px
  viewport sees the wide layout and passes.
- **Evidence:** issue #33 (intake review row, seam moved `sm` → `md` after a
  test drive found the title crushed to 26px across 640–755px); issue #35
  (settings measured 519px on General and 640px on Data at a 390px viewport);
  0.8.0's nav bar; issue #14. **The CI-only failure, 2026-08-25:** that same
  `md` seam left the title 104px against a 100px floor locally and 92px on the
  GitHub runner, because the badge and the select in its budget are both
  content-derived; three environments (dev box, `playwright:noble`, runner)
  produced three widths. The three settings file inputs overflowed 320px the
  same way — no declared width, so their intrinsic size followed the font.
  Fixed by moving the seam to `lg`, declaring `block w-full` on the inputs, and
  giving the locations/borrowers/platforms rows a `flex-wrap` seam.
  Re-verified under Tailwind 4.3.3 (2026-10, issue #160): `.sm\:flex-1` still
  precedes `.sm\:basis-auto` in the built app.css.
  **A row with no seam of its own still has one, inherited from its column**
  (issue #194, `d39ea14`, 2026-11-23): Scan's new barcode + button row used
  the `store.html` pattern (`flex-1 min-w-0` input), which is safe at full
  width. On Scan the row sits in a one-third grid column from `sm` up, and at
  640px the input measured 73px of content. Fixed with `flex flex-wrap` and a
  `min-w-36` floor on the input, so the button wraps below it instead. Copying
  a row that passes on one page proves nothing about a narrower parent.
  **Locale and user data are width axes too** (`feat/nav-grouping`,
  2026-11-27). The ten-tab nav row fit in English with a short name and
  overflowed by up to 203 px at 1024 in German/Italian with a 28-character
  display name; the old guard sampled five widths in English only. A
  `truncate` with no width never truncates — the account name span had one
  and grew without bound. **And size a guard's input against the layout
  *after* the fix, not the probe that found the bug:** once the row was
  grouped, the probe's 28-character name fit even with the cap removed (de
  kept 38 px), so the sweep could not see the cap; 40 characters made the
  cap-removal mutation fail at 1024/1032 (`296c10d`).
- **Verify:** the responsive gate measures every top-level page at
  320/390/430/640/768/1024 for both overflow *and* text columns squeezed under
  80px. A breakpoint's own width is the worst case for the layout it turns on,
  which is why 640 and 1024 are in the list. Add the width of any new seam.

```bash
python -m pytest tests/e2e/test_responsive.py -m e2e -q
```

- **The gate only sees each page in its DEFAULT state.** It navigates and
  measures; it does not click. Anything that renders only *after* an
  interaction — a picker that opens, a panel that expands, a fragment htmx
  swaps in — is outside it, and no failure will ever tell you so. On
  `feat/cover-picker` (2026-08-25) the whole hazard was a bare
  `<input type="file">` inside the cover picker, and `test_responsive.py:67`
  walks `/item/{item_id}` with that picker **closed**. Declaring the width
  (`w-48 shrink-0` on the column, `block w-full min-w-0` on the input) was the
  entire defence; the numbers were then measured by hand at 320 px and 390 px
  rather than assumed. **When your element only exists after a click, the gate
  is not your gate — measure it yourself and put the numbers in the commit.**
  Measure **element boxes**, not only `document.documentElement.scrollWidth`:
  a child of a `position: fixed` bar (the Browse bulk bar) can stick out past
  the viewport without widening the document at all. On
  `feat/tags-manage-and-apply` (2026-09-23, `f10de5e`) the document reported
  no overflow at 320 px while the Series group's Apply button already ended at
  344 px (a pre-existing overflow, not introduced there). Hit again on
  `feat/issue-145-csv-roundtrip-fields` (2026-10-09, `1f09957`): the new
  Language group, copied from the Series group's classes, ended at 349.7 px
  in a 320 px viewport; `flex-wrap` plus an `sm:`-only divider brought it to
  302.8. **A new bulk-bar group is born overflowing if it copies a sibling's
  classes** — wrap it, and assert its boxes in E2E as
  `test_bulk_language_group_stays_in_viewport` does.
- **Status:** gated — `tests/e2e/test_responsive.py` (in `make test-e2e` and
  in CI), *for content in a page's default state only* (see above). The gate
  catches the *consequence*; the two rules above are how you fix it once it
  fires, which is why this entry stays rather than shrinking to a one-liner.
  Opt an element out with `data-narrow-ok`.

## G44 — When adding a suite-wide listener to Playwright `Page` objects

- **Rule:** Attach it at **every `new_page()` construction site**, not at the
  shared `page`/`authed_page` fixtures — most Page objects are built directly
  (UA override, offline toggle, unauthenticated view, setup wizard), and a
  guard wired only to the fixtures *looks* suite-wide while seeing two of
  fourteen pages. `attach_page_guard(ctx.new_page())`, plus
  `assert_page_clean()` before the owning context closes — at the end of the
  test body, never in a `finally:`, where it would mask the real failure.
- **Gap (deferred, codex-M3):** a page the browser opens itself is guarded
  only after it exists. `tests/e2e/test_card_creator_links.py:38-41` attaches
  after the Ctrl-click tab opens, so the tab's first request is missing from
  its record; the lint checks `new_page()` only. The second `expect_page` site
  (`tests/e2e/test_scan_queue.py`) attaches before the click, with
  `ctx.once("page", attach_page_guard)`; copy that. Revisit trigger: a red run
  of the first test with an empty popup record.
- **Status:** linted — `make check-tests`.

## G45 — When one helper fans out over several metadata providers

- **Rule:** Check each provider's **return shape** before routing them through
  a shared helper. This repo's metadata clients are not uniform, and unifying
  the *outer* type did not unify the inner one. The seven re-typed lookups all
  answer a `ProviderResult` now, but its `.payload` is still a **dict** for
  `tmdb.lookup_by_title` / `upcitemdb.lookup` / the four ISBN clients and a
  **list** for `igdb.search_games`.
  A helper written against "the first result with a payload" silently hands a
  list to code that indexes a dict. Adapt at the call site
  (`result.with_payload(result.payload[0])`) and state the helper's contract in
  its docstring.
- **Updated 2026-08-28** (`05671bc`, plan `provider-outcome-type`): the trap
  moved one layer down rather than closing. `_first_hit` now carries a
  `ProviderResult` and `_scan_upc_game`'s `search_one_game` unwraps `[0]` into
  a fresh record before the ladder sees it — same adapter, new shape.
- **Updated 2026-08-29** (plan `issue-49-search-outcomes`): the sentence this
  Rule used to carry — "`tmdb.search_movies` and `openlibrary._search` were
  never re-typed and still return a bare list" — is **gone, and its removal is
  the point**. Those two, plus `igdb.search_game_art` and
  `covers.search_covers`, now answer a `ProviderResult` like the rest. The
  outer type is uniform across ten functions; the **inner** one still is not,
  which is the whole entry. Re-typing more clients does not close this — it
  widens the set of places a list can be handed to code expecting a dict. The
  Verify greps below are what tell you where the boundary currently sits;
  read them rather than trusting any list written into this Rule.
- **Updated 2026-09-17** (plan `issue-117a-author-loss-at-ingest`): the trap
  was closed *at the helper* for the first time. `authors.join_names` raises
  `TypeError` on a bare string, and the one client whose payload can be either
  shape (`hardcover.search_books`) wraps the string at its call site. A helper
  that raises on purpose moves the question to **every** caller: is there a
  handler above it? The plan said the raise "surfaces inside `lookup`'s
  existing parse guard" for both Google Books sites. One of them was in
  `search_by_title_author`, which had no guard, and its only caller catches
  `httpx.HTTPError` alone, so `fetch-synopsis` would have answered 500.
  Cross-vendor plan review caught it before any code existed (`da58115`).
  List the enclosing function of each call site, not only the module.
- **Updated 2026-12-24** (plan `defect-sweep-2026-12m`): Open Library, Google
  Books and Hardcover's edition and library answers no longer lean on a parse
  guard for this. They read the list through `provider_fields.texts`/`objects`,
  which drop a bare string or mapping, so the raise is not reached and the book
  is kept without authors.
- **Why:** the failure is invisible on paper and total at runtime. Issue #36's
  implementation plan specified one search ladder for the film and game paths
  and asserted the save tail was unchanged — correct for TMDb, wrong for IGDB,
  because the pre-existing game path unwrapped `results[0]` at a line the
  rewrite deleted. Every successful game barcode scan would have returned
  HTTP 500 (`AttributeError: 'list' object has no attribute 'get'`). A test
  asserting only the *sequence of queries* the ladder sent still passes against
  it; the pin has to assert the **stored fields**. Caught by cross-vendor plan
  review before any code existed, and reproduced during the run: reverting the
  adapter yields `TypeError` in the save tail.
- **Evidence:** `995f377` (2026-08-24, issue #36 — `_first_hit` documents a
  `tuple[dict, str] | None` contract and `_scan_upc_game` wraps IGDB in a local
  `search_one_game` adapter);
  `tests/test_scan_upc_enrichment.py::TestGameScanClimbsTheSameLadder::test_a_hit_stores_the_igdb_metadata_not_the_result_list`.
- **Verify:** the shapes still disagree, so the trap is still live:

```bash
grep -rn -- "-> list\[dict\]\|-> dict | None" app/services/*.py
```

  (a multi-line signature puts the annotation on its own line, so do not anchor
  this on `^async def` — an anchored grep misses exactly that shape. Expect
  **both** shapes in the output. Since the seven scan-path lookups moved to
  `ProviderResult`, read the payload shapes too:

```bash
grep -rn "provider_result.found(" app/services/*.py
```

  A `found(..., [..])` beside a `found(..., {..})` is the live disagreement;
  only one shape across both greps means the clients were unified and this
  entry retires.)
- **Status:** documented. Not a lint candidate — deciding whether a given
  helper fans out over providers needs judgement, not a grep.

## G46 — When a search falls back to a shorter query

- **Rule:** Put a floor under how short a fallback query may get, and never let
  the shortest rung overwrite a field the user will read as fact. A provider
  search for one common word does not fail — it returns *a* confident match for
  a different work, and the scan card then announces the wrong title as added.
- **Why:** Retail titles need shortening (`Goodfellas [DVD]  Feature Thriller
  Drama …` matches nothing intact), so a ladder is right. But the same ladder
  turns `Tom & Jerry: Lost Dragon / Giant Adventure` into `Tom` and
  `Super Mario: Odyssey` into `Super`, and `_first_hit` takes the first truthy
  result with no agreement check. The pre-ladder behaviour — file the raw title,
  no metadata — was thin but never wrong; an unfloored ladder trades that for
  another film's synopsis, year and cover. The failure is invisible to a test
  that asserts *which queries were sent*: the sequence is correct and the result
  is someone else's film. Pin the **stored fields** against a rung that should
  not exist.
- **Evidence:** `a48f7bd` / `995f377` (2026-08-24, issue #36) introduced the
  unfloored rung; `95b6031` added `MIN_SOLO_WORD`. Reproduced in diff review by
  scanning a UPC whose first two rungs miss — the item filed as *Tom at the
  Farm*. Confirmed fixed live in the test drive: the real barcode sent
  `Tom & Jerry` and never `Tom`.
- **Verify:** both halves — the floor, and that the floor did not eat the rung
  the ladder exists for:

```bash
python -c "from app.services.upcitemdb import search_queries as q; \
  assert 'Tom' not in q('Tom & Jerry: Lost Dragon [DVD]'), q('Tom & Jerry: Lost Dragon [DVD]'); \
  assert q('Goodfellas [DVD]  Feature Thriller Drama')[-1] == 'Goodfellas'"
```

- **Second instance, and the sharper half of the rule** — `15a8244`
  (2026-08-29, issue #43). A `PlayStation 5 Console` barcode filed as
  *"PlayStation: Makers & Gamers - Street Fighter"*. `MIN_SOLO_WORD = 7` did
  not help: `"PlayStation"` is eleven characters and clears the floor legally.
  **The floor measures length, and length is not the only thing that can be
  wrong with a rung.** The fix was not a shorter ladder but declining to climb
  it at all for one input class — a title naming console hardware, which
  `detect` had recognised all along and discarded. Where a floor cannot
  separate the cases, ask whether the *caller* already knows enough to skip
  the search.
- **Pinning the stored fields is necessary and not sufficient — the stub must
  answer.** This entry says "pin the stored fields against a rung that should
  not exist", and a first draft of #43's tests did exactly that and still
  passed against the bug. The reason: the stub returned `no_match` for every
  rung, so the miss path filed `queries[0]` — *the same value the fix files*.
  Removing the fix reddened only the call-count assertion; the stored-title
  assertion never moved. A provider stub must **return the confident wrong hit
  the real provider returns** (`tests/test_scan_upc_enrichment.py`'s
  `TestARecognisedHardwareScanAsksNobody._WRONG_FILM`), or the stored-field
  pin is asserting against a branch it does not mean to — **G31**'s "which
  branch does your pin land in", in its provider-test form. Caught by running
  the mutation, which is the only reason anyone knew.
- **Third instance, same lever, no new floor** — `9fd9425` (2026-08-30). Four
  PC CD-ROM game titles (`Myst PC CD-ROM`, `Command & Conquer Red Alert
  (PC CD-ROM)`, …) carried no `_PLATFORM_MARKERS` member, so they filed as
  `dvd`/`none` and climbed the film ladder; `Command & Conquer Red Alert
  (PC CD-ROM)` descended to **`Command`**, seven characters, clearing
  `MIN_SOLO_WORD = 7` legally. The fix was again not a shorter ladder but two
  tokens in the tier-2 tables (`PC CD` in `_PLATFORM_MARKERS`, `CD-ROM` in its
  own `_MEDIUM_MARKERS` arm below format), which forks those titles to IGDB and
  takes them off the film ladder entirely. **The pattern across all
  three: the remedy has never once been the floor.** Twice it was teaching the
  caller to recognise the input, once it was declining the search outright. If
  your instinct on the next instance is to raise `MIN_SOLO_WORD`, that is the
  tell you have not found the class yet.
- **The stub must lie, *and* its lie must be distinguishable.** The rule above
  says the stub returns the confident wrong hit. A run of the CD pins
  (`1104b4a`) found the second half: the plan specified the wrong film's title
  as `"Rumours"`, and one of the real records is `Fleetwood Mac - Rumours - CD`,
  which a `cd` verdict files under its **full raw title** (no provider, so no
  ladder, so `search_queries[0]` is the whole string). The card assertion
  `assert WRONG_FILM not in resp.text` would then have reddened on the
  *correctly filed* row and stayed silent about the bug. Pick a stub value with
  **zero substring overlap** against every real title in the parametrise list,
  and say in the test that you checked.
- **Fourth instance — and the deferral that hid it was an unmeasured
  number** — `75c5b06` (2026-09-01, plan `scan-hardware-no-platform`). The
  prior plan deferred brand-named hardware (`Sony PULSE 3D Wireless Headset`)
  on the argument that "the shortened title stops at three words". True for
  `Sony` — four characters, under `MIN_SOLO_WORD` — and false for every
  brand of seven or more: `Logitech G Pro X Gaming Headset` descends to bare
  `Logitech`, legally. Nobody had run `search_queries` over more than the one
  example. The remedy was again the caller recognising the input (a
  `_HARDWARE_BRANDS` table as the second half of the hardware conjunction),
  not the floor. When a deferral rests on a claim about the ladder, run the
  ladder over a dozen inputs before writing it down.
- **A stub keyed on the rung you expect misses the rung you get.** The
  sibling hardware classes key `_WRONG_FILM` on the one-word rungs
  (`PlayStation`, `Nintendo`, `Xbox`). Two brand shapes bottom out at
  different rungs — `Logitech` and `Sony PULSE 3D` — so a dict keyed the same
  way answers `no_match` for every rung the second shape sends, and the miss
  path files `queries[0]`, the value the fix files. The per-rung dict only
  ever worked because those titles all shared a rung. Where a class scans
  titles whose ladders differ, answer **every** query with the wrong hit and
  say why in the fixture.
- **Status:** documented. Not a lint candidate — how short is too short is a
  judgement about the provider, not a grep.

## G47 — When a service client swallows every exception

- **Rule:** A client whose `except Exception: return None` is deliberate must
  say which callers depend on it, and its caller must not keep an unreachable
  network-error branch above it. Decide once whether "offline" and "no such
  record" are the same outcome — they are not, to the user.
- **Why:** `upcitemdb.lookup` swallows `httpx.ConnectError` by design so an
  unknown barcode reaches the manual-add form. That also makes `_scan_upc`'s
  `except (httpx.TimeoutException, httpx.NetworkError)` handler — and its
  "Metadata lookup failed — check connectivity" message — dead code that reads
  as live. A self-hoster with broken DNS is told the disc was not found and the
  scan is logged `not_found` rather than `error`, so the log the troubleshooting
  docs point them at agrees with the wrong story. This is the same auth-vs-empty
  distinction issue #36 fixed for TMDb, one client over.
- **Evidence:** pre-existing on `main` via `tmdb.lookup_upc`; carried forward by
  `a48f7bd` (2026-08-24). Probed in diff review by raising `httpx.ConnectError`
  from `outbound.fetch`: the body contains "not found", never "connectivity".
- **Closed on `feat/issues-42-44-scan-outcome-honesty`** (2026-08-27). Two
  tasks, one per face of it: **T2** (`758004b`) gave IGDB an `IgdbAuthError` so
  a rejected Twitch credential stops looking like an empty result, and **T5**
  (`1b22096`) closed the stated core — `upcitemdb.lookup` re-raised
  `httpx.TimeoutException` and `httpx.NetworkError` while still swallowing
  every "no such record" failure to `None`, so an unresolvable barcode still
  reached the manual-add form and a broken resolver reached the connectivity
  card. The scan is logged `error` rather than `not_found`, so the log agrees
  with the card.
- **Re-stated 2026-08-28** (`8a18f51`, `85dad35`, plan `provider-outcome-type`):
  **no client raises for this any more**, and the rule reads the same either
  way — decide once whether "offline" and "no such record" are the same
  outcome, then make sure the caller's handling of the answer is *reachable*.
  `upcitemdb.lookup` returns `transport_failed`; `_scan_upc` checks the outcome
  instead of catching, and `IgdbAuthError` / `TmdbAuthError` are gone. The same
  pass found the entry's other face on the book path: `scan_isbn`'s
  `except httpx.TimeoutException` / `NetworkError` arms had become dead code
  that reads as live, because `_fetch_preview_cover` swallows everything of its
  own — deleted, with the connectivity card now rendered from the cascade's own
  `transport_failed` outcome. **A handler for an exception nothing can raise is
  the same defect as a swallowed exception, pointing the other way.**
- **Verify:** the grep below **still returns hits, and they now mean the
  opposite** — the branch is live, not dead:

```bash
grep -n "check connectivity" app/routers/items_common.py
```

  and, since 2026-08-28, on the book path too:

```bash
grep -n "check connectivity" app/routers/items.py
```

  What proves it is a test, not a reading:
  `tests/test_scan_upc_enrichment.py::TestATransportFailureIsNotAnAbsentBarcode`
  — four pins, one of which (`test_the_card_reaches_it_through_the_real_client`)
  raises from `outbound.fetch` rather than stubbing `upcitemdb.lookup`, because
  the pins that stub the client are blind to the client's own behaviour and
  stayed green under the mutation. That last part is the durable lesson; it is
  written up as **G31**'s "which branch does your pin land in".
- **Status:** closed.

## G48 — When a test seeds through the `db` fixture and then makes a request

- **Rule:** Commit before the request. `db.commit()` (or `db.execute("COMMIT")`,
  which the older tests use) after the last `_insert_item` / `_insert_location`
  and before the first `admin_client.get(...)`. Without it the request sees an
  empty library.
- **Why:** `get_db()` commits on context-manager *exit*, and the `db` fixture
  yields from inside its own `with get_db()` block — so its commit does not fire
  until fixture teardown, after the test body has finished. Every request opens
  its own connection and cannot see the uncommitted rows. The failure mode is
  what makes this worth an entry: the test does not error, it passes
  **vacuously** — a parity assertion compares zero items to zero items, a filter
  assertion finds nothing on both sides, and the suite reports green. Most
  existing tests already commit (33 sites in `test_items.py` alone), so the
  convention exists; nothing states it and nothing enforces it.
- **Evidence:** hit while writing `tests/test_browse_parity.py` for issue #37
  (`9c284c7`, 2026-08-24) — the first draft's dropdown-parity tests all passed
  against an empty database. Fixed by committing in the `seeded_library`
  fixture; the file now also asserts `b_cards > 0` so the comparison cannot go
  vacuous again.
- **And seed enough rows for the thing you are asserting.** The same test
  file's load-more pins need the *sentinel* to exist, and `DEFAULT_PAGE_SIZE`
  is 60 with `has_more = (offset + per_page) < total` (`app/routers/items.py`)
  — so page 1 carries a sentinel only above 60 rows and **page 2 only above
  120**. A plan that said "61+" would have put no sentinel on page 2 at all.
  This half fails loudly rather than vacuously, but it is the same question
  asked twice: what does the request actually see? (`16adb7d`, 2026-08-25,
  issue #30 — `tests/test_browse_columns.py` seeds 121 and asserts both.)
- **Verify:** judgement — but a seeding test with no commit is greppable:

```bash
grep -Ln 'commit' $(grep -rl '_insert_item' tests/*.py)   # candidates to eyeball
```

- **Status:** documented — a lint candidate: "a test that calls both
  `_insert_item` and a `*_client.get/post` must contain a commit between them"
  is mechanically checkable in `scripts/check_test_conventions.py`.

## G49 — When a UI action is gated on a credential that has more than one field

- **Rule:** Enumerate **every operand** in the client-side guard independently,
  and check each one against what the endpoint actually falls back to. A
  presence flag for one member of a compound credential does not satisfy the
  others, and a second action on the same card has usually copied its own guard
  rather than consuming the flag — so it needs its own edit and its own pin.
  Both copies of a duplicated guard (a template's `:disabled` and the method's
  early return) move together or the button lies about itself.
- **Why:** issue #39 made the Test-button gates read credential *presence*
  rather than "there is a row in `settings`". Audiobookshelf still did not work,
  because its Test button also gated on the **URL**: `abs_url` is in
  `SECRET_ENV_VARS` but is not a `SENSITIVE_KEY`, so a `SENSITIVE_KEYS`-shaped
  flag had no member for it and the card kept reading the URL out of the
  row-only `get_all_settings()` dict (G15 again, third instance in one file).
  The plan shipped a token-only flag on paper and a cross-vendor plan review
  caught it before any code existed. Verifying that finding then turned up a
  *second* action on the same card — **Sync Now**, gated on `!absUrl ||
  !absToken` where `absToken` is never initialised from the dataset — broken
  even for a fully DB-saved config and filed as **#41**. One flag, three
  consumers, two defects: #39 fixed the Test button and its `absTestReady`
  consumer; #41 fixed Sync Now's `:disabled` **and** `startSync()` itself,
  which had no guard at all — the template attribute was the only layer
  standing between a typed-but-unsaved credential and a live request to an
  endpoint that reads only the stored row.
- **Evidence:** `ba5a433` (2026-08-25, issue #39) — `abs_url_present` plus
  `data-abs-url-present`, with the guard moved in **both**
  `app/templates/fragments/settings/integrations.html` and
  `testAbs()` in `static/js/components-settings.js`;
  `tests/test_settings_masking.py::TestEnvOnlyCredentials::test_abs_url_and_token_both_env_only_enable_gate`
  pins it. Plan review R1, `.devdocs/archive/completed/plan-issue-39-env-only-credentials-review-codex.md`.
  `047e1a5`, `59bb3c8`, `b5676f3` (2026-08-25, issue #41) — `absSyncReady` and
  `syncLabel` getters plus a guarded `startSync()` in
  `Alpine.data('absSync', ...)` (`static/js/components-settings.js`), the
  matching `:disabled`/`x-text` attributes in `integrations.html`, and
  `tests/e2e/test_settings_abs_sync_guard.py` pinning all four configurations
  (DB-saved, env-only, unconfigured, typed-but-unsaved) in a real browser.
  Sync Now gates on **availability** (`absUrlPresent && absSaved`), not
  availability-or-typed like Test (`(absUrl || absUrlPresent) && (absToken ||
  absSaved)`) — the two questions genuinely differ because the two endpoints
  read credentials from different places: `/api/sync/audiobookshelf/test`
  reads the POST body first and falls back to `get_setting`
  (`app/routers/sync.py:50-51`), while `/api/sync/audiobookshelf/stream` reads
  **only** the stored row and never looks at the request
  (`app/routers/sync.py:204-205`). Collapsing the two guards into one shared
  getter — the fix issue #41 itself suggested — lights Sync Now up for
  typed-but-unsaved credentials, which the server then answers `URL and token
  required`.
- **Verify:** the recipe still works — compare each endpoint's fallback keys
  with every operand of the guards in front of it (prints the two lists to
  eyeball). Re-run 2026-08-25:

```
$ grep -n ':disabled=' app/templates/fragments/settings/integrations.html
51:  :disabled="absTesting || !absTestReady"
84:  :disabled="syncing || !absSyncReady"
...
$ grep -n 'get_setting(db, "' app/routers/sync.py
50: url = url or get_setting(db, "abs_url")       # /test — falls back
51: token = token or get_setting(db, "abs_token")
204: abs_url_val = get_setting(db, "abs_url")     # /stream — no fallback, no request read
205: abs_token_val = get_setting(db, "abs_token")
```

  Two disjoint operand sets is expected and correct here — `absTestReady` and
  `absSyncReady` are deliberately different guards for deliberately different
  endpoints (see Evidence). A single shared getter passing this same eyeball
  check would be the bug, not the fix.
- **Status:** documented, not linted — deciding which operands a given action
  genuinely needs cannot be grepped. No open instance as of this branch: #41
  shipped browser coverage (`tests/e2e/test_settings_abs_sync_guard.py`)
  pinning the Test/Sync-Now asymmetry directly, so a future collapse of the
  two getters fails a test rather than waiting to be noticed by hand.

## G50 — When a test fixture boots a subprocess and calls it an unconfigured install

- **Rule:** Copying `os.environ` is **not** an unconfigured baseline. Remove
  every integration-override variable first, then apply the fixture's fixed
  values, then the caller's `env_extra` **last** so a test can always opt back
  in. A long-lived shared fixture may keep inheriting (its contract is what the
  existing suite runs on) — but any factory that claims to control a
  *configuration matrix* must isolate the variables it claims to control.
- **Why:** `SECRET_ENV_VARS` beat the DB row (`app/config.py:153-162`), so on a
  developer's or CI runner's host that exports `ABS_URL`/`ABS_TOKEN` a
  nominally plain throwaway server renders Audiobookshelf as **configured** —
  `data-abs-url-present="1"`, `data-abs-saved="1"`, Sync Now enabled. The
  "unconfigured" and "typed-but-unsaved" cases then fail for the host's state,
  or worse pass while asserting over the wrong configuration. `tests/conftest.py`
  has done this clearing for the **unit** suite since issue #39; the E2E path
  boots a subprocess and never got the equivalent.
- **Iterate `.values()`, not the mapping.** `SECRET_ENV_VARS` is
  `setting_key -> ENV_NAME`, so `for name in SECRET_ENV_VARS` yields `abs_url`
  and clears nothing — a silent no-op, and precisely how this stayed invisible.
  `app/routers/pages.py` iterates the *keys* (`is_env_override` takes a settings
  key) while a fixture needs the *values*; the two collide in exactly the way
  that makes it easy to get backwards.
- **Evidence:** `59bb3c8` (2026-08-25, issue #41) — `_boot_server(env_extra,
  *, clear_env=())` in `tests/e2e/conftest.py`, with `server_factory` passing
  `clear_env=SECRET_ENV_VARS.values()` and `live_server` passing none, which is
  what keeps the existing 126-test contract byte-for-byte. Raised as R1 of the
  cross-vendor plan review before any code existed
  (`.devdocs/archive/completed/plan-issue-41-abs-sync-guard-review-codex.md`);
  verified by reading `/proc/<pid>/environ` of the booted child.
- **Also cleared by `server_factory`: `FORWARDED_ALLOW_IPS`** (`cd2735d`,
  2026-09-26, #124). Since proxy-header-auth (`9f3b3867`, 2026-12-02) the
  harness boots uvicorn with `--no-proxy-headers` and the app applies
  `SHELF_TRUST_PROXY` itself, so `_boot_server` strips `SHELF_TRUST_PROXY`,
  `SHELF_TRUSTED_PROXY_AUTH`, `SHELF_PROXY_AUTH_HEADER` and
  `SHELF_PROXY_AUTH_ADMINS` from every baseline; a host value of any of them
  would change which peers may set the scheme or sign users in. `tests/e2e/test_transport_scheme.py` must pass
  under `FORWARDED_ALLOW_IPS=10.0.0.5`; with the variable not cleared, 3 of
  its 4 tests go red.
- **Verify:** the configuration-matrix tests must stay green with the pytest
  parent itself configured — if this goes red, the clearing is not reaching the
  child:

```bash
ABS_URL=http://inherited.invalid ABS_TOKEN=inherited-token \
  python -m pytest tests/e2e/test_settings_abs_sync_guard.py -m e2e -q \
  -k 'unconfigured or typed_but_unsaved'
```

- **Status:** documented. Lint candidate — a rule that a `subprocess.Popen`
  `env=` built from `**os.environ` inside `tests/` must name `clear_env` (or
  clear `SECRET_ENV_VARS`) is mechanically checkable, and would belong in
  `scripts/check_test_conventions.py` beside the G14/G21/G44 checks.

## G51 — When an E2E assertion reads text from a pair of `x-show`-toggled spans

- **Rule:** Don't read it with `inner_text()`. A one-shot read has no retry, and
  a button whose label is two sibling spans (`x-show="!busy"` / `x-show="busy"`)
  is briefly rendered with **neither hidden** right after a tab click or a page
  load — so the read returns *both* labels concatenated. Assert through a
  retrying matcher against the visible one:
  `expect(btn.locator("span:visible")).to_have_text("Sync Now")`.
- **Why:** the failure is a string mismatch, so the message blames the copy
  (`'Sync NowSyncing...' != 'Sync Now'`) rather than the wait — and it is
  timing-dependent, so it reproduces in the test that navigates least and not
  in its sibling. Playwright's `expect(...).to_have_text()` auto-retries until
  the assertion holds or times out; a bare `inner_text() ==` comparison does
  not, and neither does asserting on the button's own text without narrowing
  to `span:visible`.
- **Evidence:** `b5676f3` (2026-08-25, issue #41) —
  `tests/e2e/test_settings_abs_sync_guard.py`'s `_sync_label()` helper. The
  first draft used `sync_btn.inner_text()` and caught both spans in the
  env-only case (which lands on the card with less navigation ahead of it)
  while passing in the DB-saved case, which had a form submit and redirect in
  between.
  **The settled case too (2026-12-14):** `to_contain_text` on the parent reads
  text content, so a span that `x-show` keeps hidden still matches. An
  assertion that a sentence is shown therefore passes when it is hidden. Assert
  each sentence with `get_by_text(...)` and `to_be_visible()` /
  `to_be_hidden()`. Found when the series disclosure test in
  `tests/e2e/test_buy_links.py` (`f56b5ced`) stayed green under a mutation.
- **Verify:** judgement. When reviewing an E2E text assertion on Alpine-rendered
  copy, ask whether the locator can match a hidden sibling and whether the
  matcher retries.
- **Status:** documented. Not a lint candidate. Same family as G42 (which is
  the *geometry* symptom of the same unsettled `x-show` state — zero rects
  rather than doubled text) and G21 (*how* to wait); distinct trigger, so it
  gets its own entry rather than a line in either.

## G52 — When an E2E test seeds localStorage before the first navigation

- **Rule:** It needs its own `BrowserContext` **and its own login.**
  `add_init_script` must run before the first `goto`, and the shared
  `authed_page` fixture builds its context *inside* the fixture, so it cannot
  take one. A fresh context has no session cookie — `/browse` then redirects
  to `/login`, and the test dies at whatever it waited for next, which is
  never the line that is actually wrong. Reuse `authed_page`'s five-line form
  login (`tests/e2e/conftest.py`), and take `browser`, `setup_admin` and
  `live_server` as fixtures.
- **Why:** the symptom points away from the cause. The failure surfaces as a
  30s timeout on `expect(td[data-col=title]).to_be_visible()` — a selector
  that is correct, on a page that was never reached — so the instinct is to
  suspect the wait, the Alpine mount, or the selector. Nothing in the traceback
  mentions authentication. It is worth an entry because localStorage-seeding is
  the *only* way to test a client-owned preference at first paint, so any
  feature storing state in `localStorage` meets this on its first E2E test.
- **Evidence:** raised as a plan-review finding against
  `plan-issue-30-browse-columns-impl.md` T7 before it was written
  (2026-08-25), then hit the same way in T6. Both tasks now carry a helper
  that does the login: `_login_with_seeded_storage` in
  `tests/e2e/test_browse.py` and `_browse_list_at` in
  `tests/e2e/test_responsive.py` (`77f861e`, `6d9c8a7`).
- **Verify:** every self-built context that navigates to an authenticated page
  logs in first — each hit below should sit near a `input[name=password]` fill:

```bash
grep -rn 'add_init_script' tests/e2e/
```

- **Status:** documented — a lint candidate: "a test that calls
  `browser.new_context()` and later navigates anywhere but `/login` must fill
  `input[name=password]` in between" is mechanically checkable in
  `scripts/check_test_conventions.py`.

## G53 — When a guard greps raw source for a construct

- **Rule:** Do not write that construct in a **comment** in a file the guard
  scans. A text-scanning guard cannot tell code from prose about code, so an
  explanatory comment quoting the very thing it forbids becomes a false
  positive — and the tempting fix is to weaken the guard.
- **Why:** the comment that trips it is usually the *good* comment, written by
  someone documenting the rule for the next reader, so the failure arrives
  attached to prose that is manifestly correct. That is exactly the pressure
  that gets a guard loosened. Two options are legitimate: reword the comment,
  or make the guard strip comments before scanning — pick by whether the
  construct is meaningful in prose. Never relax what the guard asserts.
- **Evidence:** `feat/issue-30-browse-columns` produced both halves within one
  task (2026-08-25). `item_grid.html`'s and `item_row.html`'s new comments
  explained that the cells carry no `hidden md:table-cell` class — tripping the
  planned "no `table-cell` in the list fragments" pin, fixed by rewording to
  "responsive hide-at-a-breakpoint" (`d941260`). The same comment said "one
  `<th>` in this file, looped", inflating the "exactly one `<th`" count to two;
  there the test was right to strip `{# … #}` first, because `<th>` in prose is
  genuinely not markup (`16adb7d`). Same family as **G32**, where
  `check_alpine_csp.py` scans raw template text and flags a server-side Jinja
  subscript as an htmx event filter — same cause, different trigger.
- **The guard's pattern is wider than its name — read the regex, not the
  test name.** `tests/test_item_write.py::…::test_deleted_at_is_written_by_exactly_four_functions`
  says "written by four functions", but it matches `deleted\s*_\s*at\s*=`
  anywhere in `app/` outside `#` comment lines: **docstrings**, an equality
  test (`deleted_at ==`), and a **local variable** named `deleted_at`. It
  tripped twice in one plan (`feat/soft-delete-export`, 2026-09-23): a
  docstring quoting the new `deleted_at = COALESCE(?, …)` statement (T1,
  `b859168`, reworded to prose), and `deleted_at = _valid_deleted_at(...)` as
  a local in `archive.apply_plan` (T5, `f95c2fe`, renamed `trash_stamp`).
  Neither was a write. Name locals after what they hold (`trash_stamp`), and
  describe the column's assignment in words.
  A **result dict's key** trips it too: `match["deleted_at"] = stamp` in
  `barcode_resolve.resolve` (overwriting a row's key with a copy's stamp, no
  database write at all) went red in `feat/copy-labels` T2 (`2f000ad`,
  2026-10-19). Compute the value in SQL (`COALESCE(i.deleted_at,
  c.deleted_at) AS trash_stamp`) and build the dict in one literal
  (`{**row, "deleted_at": stamp}`), which the pattern does not match.
- **Verify:** judgement. When a text-scanning guard fires, read the hit before
  the rule: if it is inside a comment, the guard is not wrong about the file.
- **Status:** documented. Not a lint candidate — a lint for this would need
  the same comment-awareness the guards themselves lack.

## G54 — When an htmx control's response has to land somewhere specific

- **Rule:** Every control that triggers a swap needs its swap destination
  decided **on the control itself**. htmx falls back to the **triggering
  element** when nothing in the control's own ancestor chain carries an
  `hx-target` — and a target on the button that *loaded* a fragment is not
  inherited by controls *inside* that fragment, because the loader is a
  sibling of the container, not an ancestor of its contents. Two shapes, one
  rule:
  - **A control that replaces a container** carries the explicit
    `hx-target="#that-container" hx-swap="innerHTML"`.
  - **A control whose route returns an empty body** carries
    `hx-swap="none"` and **no** `hx-target` at all. Otherwise htmx's default
    (`innerHTML` into the trigger) blanks the control's own label, or the
    surrounding UI, on the way past. `HX-Redirect` still navigates on success
    regardless of swap, so `none` costs nothing.
- **Why:** both failures are invisible to every test that reads status codes
  and DB state, and neither looks like a targeting bug when it fires — the
  request succeeds, the server is right, and the page quietly eats itself.
  The first shape renders an entire picker inside one grid cell; the second
  wipes the surrounding controls the instant an upload is *rejected*, which
  is exactly when the user needs them.
- **Evidence:** `feat/cover-picker` (2026-08-25). The Codex plan review
  caught both on paper before any code existed, which is the only reason they
  are cheap. `fragments/cover_search.html`'s candidate tiles carried only
  `hx-post`/`hx-vals`; the sole `hx-target="#cover-candidates"` sat on the
  loader button in `item_detail.html`, a **sibling** of
  `<div id="cover-candidates">`. Making the failure path re-render the whole
  gallery would therefore have swapped the gallery into the clicked tile
  (`c9c58b4`). Separately, `cover-upload` and `cover-remove` both return an
  empty body by design, so both controls are `hx-swap="none"` with no target
  (`a73a297`, `830575a`). Pinned in `tests/test_covers.py`'s
  `test_fragment_wiring_targets_and_swap_modes` — which extracts each
  element's **own opening tag** by regex, because a page-level
  `assert "hx-target" not in html` is trivially satisfiable and defends
  nothing when sibling elements legitimately carry one.
- **Verify:** every request-issuing element in a swapped-in fragment settles
  its own destination — an `hx-target`, or `hx-swap="none"` (empty body), or
  `hx-swap="outerHTML"` (it replaces itself, e.g. a load-more sentinel). Must
  print the OK line. **A plain `grep` does not work here** — these attributes
  wrap across lines, so a line-based check reports every multi-line tag as a
  violation and gets ignored within a day:

```bash
python3 -c "
import re, pathlib
bad = []
for p in sorted(pathlib.Path('app/templates/fragments').glob('**/*.html')):
    src = p.read_text()
    for m in re.finditer(r'<[a-z]+\b[^>]*hx-(?:post|get|put|delete)=[^>]*>', src, re.S):
        if re.search(r'hx-target|hx-swap=\"(none|outerHTML)\"', m.group(0)): continue
        bad.append(f'{p}:{src.count(chr(10),0,m.start())+1}')
print('\n'.join(bad) or 'OK: every swap destination is explicit')
"
```

- **Status:** documented — a lint candidate, and the check above is already
  most of one. What stops it graduating is the *pairing*: whether a control
  should have a target or `none` depends on what its route returns, which the
  template cannot know. The check proves a decision was made, not that it was
  the right one.

## G55 — When a size ceiling is enforced after the whole body is in memory

- **Rule:** Bound the read, then validate. `await upload.read()` with no
  argument allocates the entire upload before any ceiling is consulted, so a
  `len(content) > MAX` check downstream rejects the request without ever
  having bounded the memory it cost. Read `MAX + 1` instead — the extra byte
  is what lets the existing `> MAX` branch still fire — and leave the
  validation exactly where it is.
- **Why:** the check reads as if it protects the process, and it does not. It
  protects the *stored file*. Nothing fails, no test goes red, and the gap is
  invisible until someone posts something large. This is hardening rather
  than wrong behaviour wherever the route is authenticated, which is why it
  is worth one argument and not worth a redesign.
- **Evidence:** raised as R5 by the Codex review of `feat/cover-picker`
  (2026-08-25) and applied in `a73a297`:
  `content = await cover_file.read(covers.MAX_COVER_SIZE + 1)`, with
  `save_uploaded_cover`'s existing `> MAX_COVER_SIZE` branch unchanged
  (`app/services/covers.py:100`).
- **The last three call sites were bounded on 2026-11-29** (`4cb75a28`, plan
  `request-edge-hardening`): the manual-add cover upload (`items.py`), the
  photo-intake upload (`intake.py`) and the DB restore (`settings.py`, now
  `MAX_RESTORE_SIZE`). This entry was written in 2026-08 knowing those three
  violated it, and they stayed that way for three months — G29's lesson,
  documenting a rule is not enforcing it. A per-route bound still runs only
  after Starlette has parsed the form; the edge cap is `app/body_limit.py`,
  and a new upload route needs a row there as well as `MAX + 1` here.
- **Its download twin is `outbound.fetch_capped`** (SR-covers, `650bef4a`):
  the same rule for a response body. `outbound.fetch` buffers `resp.content`
  whole; `fetch_capped(..., max_bytes=)` streams, rejects an over-cap
  `Content-Length` without reading, and stops the read at the cap. Use it for
  any outbound fetch whose body size a remote party controls.
  The Komga and RomM cover downloads were the last two that buffered first
  (`89eec0b1`, 2026-12-29). A server the user owns gets `retries=0` and no
  interval: the size limit is the only part it needs.
- **Verify:** the count of unbounded reads must stay **zero** (zero as of
  2026-11-29):

```bash
grep -rn 'await [a-z_]*\.read()' app/routers/ | grep -vc 'read([^)]'
```

- **Status:** documented — a lint candidate: "a bare `.read()` on a form file
  object" is greppable, though telling an upload apart from a small
  known-bounded read needs judgement.

## G56 — When a test stubs a whole service module with `AsyncMock()`

- **Rule:** Re-assign every **sync** helper on that stub as a `MagicMock`.
  `AsyncMock()` makes *every* attribute an async child, so a plain function
  reached through it returns an un-awaited coroutine instead of its value —
  and the calling code stores that coroutine happily. Setting `.side_effect`
  does not fix it; the lambda runs, the result is still wrapped.
- **Why:** the failure is silent in exactly the assertions people write for a
  fan-out. This repo's service modules deliberately mix the two — `tmdb`
  has async `search_movies`/`search_posters` beside sync `_auth`/`image_url`,
  `igdb` has async `search_game_art` beside sync `image_url`/`_escape`/
  `_parse_game` — so `monkeypatch.setattr(covers, "tmdb", AsyncMock())` is the
  natural stub and it silently poisons the sync half. On `feat/cover-sources-media`
  two cover-gallery cap tests (`len(result) == 12`) passed **vacuously**: every
  candidate's `url` was a coroutine object, which has a length-1 list around it
  just like a string does. Only the two tests that compared a URL to its
  expected *string* caught it. A `RuntimeWarning: coroutine ... was never
  awaited` is emitted, but pytest buries it in the warnings summary of a green
  run.
- **Evidence:** `798e742` (2026-08-26, plan cover-sources-media T3) —
  `tests/test_cover_dispatch.py`'s `no_providers` fixture assigns
  `tmdb.image_url = MagicMock(side_effect=...)` and `igdb.image_url =
  MagicMock(side_effect=...)` explicitly, with a docstring saying why.
- **Verify:** the mixed shape is still there, so the trap is still live
  (expect hits in both lists):

```bash
grep -n "^async def\|^def " app/services/tmdb.py app/services/igdb.py
```

  Both files must show `def` and `async def` at module level. Only `async def`
  would mean the clients were made uniformly async and this entry retires.
- **Also:** the cheap general form — **assert on a value, not on a count.**
  `len(result) == 12` cannot tell a list of URLs from a list of coroutines;
  `result[0]["url"] == "https://…"` can. Where a test must count, pair it with
  one assertion that reads a field.
- **Status:** documented — a lint candidate: "a `MagicMock`/`AsyncMock`
  assigned over a module attribute whose target is a sync `def`" is
  mechanically checkable, though it needs to resolve the patched symbol.
- **The same trap one level in: a bare `AsyncMock()` standing in for one
  async call whose result the code reads as a dict** (`result.get("ok")`)
  returns an async child, so `.get` makes a coroutine nobody awaits — a
  `RuntimeWarning` and a truthy non-answer that takes the success branch.
  Give it the reply: `AsyncMock(return_value={"ok": True})`. Evidence:
  `tests/test_status_hardcover_boundary.py::_push_as`, fixed in `03525f32`
  (2026-12-11); the unit run's warning count went 10 → 12 → 10. Verify:
  `python -m pytest tests/test_status_hardcover_boundary.py -q -W error::RuntimeWarning`.

## G57 — When adding automatic detection over a field the user can also set by hand

- **Rule:** Detection may **override** a user's value only where it has a
  signal that contradicts it. Where it has no signal, the user's value stands.
  A fallback that discards every hand-set value silently rewrites the one kind
  of record detection was never able to produce.
- **Why:** the damage is invisible and it lands on exactly the data the feature
  cannot help with. Issue #36 added media-type detection over the scan form's
  dropdown. Its tier-4 fallback — "no signal, so return a safe default" —
  resolved a UPC with no usable title or category to `dvd`. At the time `cd`
  was a real `MEDIA_TYPES` member that **no code path could produce**: nothing
  read or wrote a CD from a barcode, and the dropdown was the only evidence a
  CD would ever have. Shipping that fallback would have refiled every scanned
  album as a DVD, with no test failing and nothing on screen disagreeing —
  found only by asking "which media types can detection *not* see?" while
  wiring the dispatch. The design plan had the right rule all along ("a
  *book-family* hint is wrong on a UPC… otherwise the hint stands"); the
  implementation was stricter than the design, which is the direction nobody
  reviews for.
- **The question to ask**, before writing any such fallback: *list the values
  this detector can never produce.* Each one is a value only the user can
  supply, so each one must survive a no-signal outcome. In 2026-08 that list
  was exactly `cd`, and it was one line of code away from being data loss.
- **Re-ask the question every time the detector gains an arm.** The list is not
  a constant; it is a fact about the current tiers, and it shrinks as they
  grow. `9fd9425` (2026-08-30) gave tier 2 an audio-marker arm and tier 3 a
  `Music CDs` category arm, so **`cd` came off the list** — the values
  detection can never produce are now the book family only (`book`,
  `audiobook`, `ebook`, `comic`, `manga`), which is exactly
  `_BOOK_FAMILY_HINTS`. (`kids_book` was on that list until it was retired
  as a media type; it is an input alias for `book` now and never reaches
  detection as a value of its own.) The rule did not change and the hint branch was not
  touched; what changed is which values depend on it, and that is the part a
  reader will assume is still true.
- **Evidence:** `1df2409` (2026-08-26, issue #36 T4) — `detect.py`'s tier 4
  honours a non-book hint and falls back only on a book-family or absent one;
  pinned by `tests/test_detect.py::TestADeliberateNonBookHintSurvivesTier4`
  and `test_a_deliberate_cd_choice_survives_a_product_record_with_no_markers`.
  Mutation-checked: removing the honour-the-hint branch fails four tests.
- **Verify:** the set of undetectable types is still covered — every
  `MEDIA_TYPES` key that no tier can return must survive tier 4. (The script
  below used to unpack `got, _ = d(...)`; `detect_media_type` has returned a
  `slots` `Detection` since #43, so it raised `TypeError` before it asserted
  anything — a Verify line that has quietly not run since 2026-08-29. Read
  `.media_type`.)

```bash
python -c "
from app.config import MEDIA_TYPES
from app.services.detect import detect_media_type as d
for k in MEDIA_TYPES:
    got = d('upc', k, None, None).media_type
    assert got == k or k in {'book','audiobook','ebook','comic','manga'}, (k, got)
print('every non-book hint survives tier 4')"
```

  Pinned in the suite too, so it cannot rot again silently:
  `tests/test_detect.py::TestAMusicDiscIsDetectedAsACD::test_every_undetectable_hint_still_survives_tier_4`.

- **Status:** documented. Not a lint candidate — "can this detector produce
  this value" is a question about the detector's logic, not a grep.

## G58 — When a router builds a user-facing string that a template will mark `|safe`

- **Rule:** Don't. Send the router's **state** and put the copy — and any
  anchor — in the template, where Jinja escapes it. A notice assembled in
  Python and rendered `{{ notice|safe }}` is safe only for as long as every
  branch stays a literal, and that is a property no test asserts and no lint
  checks.
- **Why:** it fails open, silently, one edit later. Issue #36's scan notice was
  built in `_scan_upc` with the Settings anchor inline and rendered `|safe`.
  Every branch *was* a literal, so it was not exploitable as written — but the
  same fragment renders a `title` that came straight off a scanned barcode via
  UPC Item DB, so the first `f"…no match for {title}"` anyone adds turns a
  provider-controlled string into stored XSS on a page the owner loads for
  every scan. The gate cannot see the difference: the tests assert on rendered
  body text and pass identically either way. Restructuring cost nothing —
  `enrich_status` plus `enrich_provider`, three `{% elif %}` arms — and all 42
  tests passed unchanged through the refactor, which is the tell that the
  router was never the right place for the copy.
- **The general form:** `|safe` is a claim about *every future value* of an
  expression, made at the point of rendering, by someone who cannot see them.
- **When it *is* defensible, and the repo's own example.** `stats.html` marks
  four chart strings `|safe`, correctly: `services/charts.py` is a dedicated
  SVG builder that runs **every** interpolated label through
  `markupsafe.escape`, and its module docstring says so in its first
  paragraph — "All label text passes through markupsafe.escape — author names
  and other user data reach SVG text nodes." That is the bar. The difference
  is not "router-built vs not"; it is whether escaping is a **property of the
  builder**, stated where the next reader will see it, or an accident of the
  current branch set. A one-off notice assembled inline in a route handler is
  the second kind, always.
- **The other half, which costs a test rather than a page.** Because the scan
  card renders `{{ detect_reason }}` **escaped** — correctly — a string the
  router built with quotes in it does not arrive intact. `detect`'s reasons are
  `Title carries a 'CD' audio tag — filed as CD.`, and the apostrophes reach
  `resp.text` as `&#39;`, so `assert "'CD'" in resp.text` fails while the reason
  is present and right. Match around the quotes, or assert on the unescaped
  `Detection.reason` at the unit level and leave the card assertion coarse.
  Found writing the CD scan pins (`1104b4a`, 2026-08-30).
- **Evidence:** `1976713` (2026-08-26, issue #36 T5) — caught in orchestrator
  review of the task diff, before the commit.
- **Verify:** every `|safe` in a template still renders something built in the
  template, not handed in by a router:

```bash
grep -rn "|safe" app/templates/
```

- **The same trap with no template at all.** A route that returns
  `HTMLResponse(f"…{title}…")` skips Jinja entirely, so the Verify grep
  above never sees it. `/api/inventory/missing` did exactly this until
  2026-09-23 (review finding D-1): stored XSS, editor → admin, because
  `scan.js` assigns the fragment with `innerHTML`. It is now
  `fragments/inventory_missing.html`. Check this form as well:

```bash
grep -rnE 'HTMLResponse\(f|html_parts' app/
```

- **Status:** documented — a lint candidate: "`|safe` applied to a bare
  context variable in `app/templates/`" is mechanically checkable, and would
  have caught this one.

## G59 — When `x-show` hides an element that also builds a URL

- **Rule:** `x-show` is not a guard for the element's other bindings. It sets
  `display: none` and nothing else — every `:src` / `:href` / `:style` on the
  same tag still evaluates on every state change, and a `:src` that evaluates
  is a request the browser makes whether or not anyone can see the element.
  Guard the binding itself, and bind the empty case to **`null`**, not `''`:
  Alpine removes an attribute bound to `null`/`undefined`/`false`
  (`[null,void 0,!1].includes(r)&&xi(e)?t.removeAttribute(e)` in the vendored
  CSP build), while `src=""` resolves against the current document and fetches
  the *page* again.
- **Why:** the symptom lands in a channel nothing was reading. A 404 on a
  subresource is not an uncaught error, so the `pageerror` guard every E2E
  `new_page()` got in v0.16.3 passes straight over it, and the element is
  invisible by construction so no visual pass catches it either. It surfaced
  only because a test drive read the browser network log by hand.
- **Evidence:** issue #46 (2026-08-26) — `scan.html:63` was
  `x-show="scanResult.cover" :src="'/' + scanResult.cover"`, and `scan.js:242`
  assigns `cover: null` for a card with no cover, so **every camera scan of a
  cover-less result fetched `/null`**. Shipped as
  `:src="scanResult.cover ? '/' + scanResult.cover : null"`, mutation-checked:
  the new E2E pin fails on the pre-fix template with
  `AssertionError: ['http://127.0.0.1:43919/null']`.
- **The second instance is already in the tree.** `item_edit.html:139` is the
  same shape (`x-show="preview" :src="preview"`) and is safe **only** because
  `preview` happens to hold `null` rather than `''` — an accident of the
  component, not a decision. Anything that changes that initial value turns it
  into this bug.
- **Verify:** a `:src`/`:href` on a tag whose `x-show` gates the same value
  must not build a string from it unguarded:

```bash
grep -rn 'x-show="[^"]*" *:\(src\|href\)=' app/templates/
```

- **Status:** documented — a lint candidate, but the grep above is the naive
  form: it catches the co-located case and misses a guard that lives on an
  ancestor. A real rule wants to ask whether the bound expression can produce
  a URL from a falsy value at all.

## G60 — When a signal has to reach callers that do not share a helper

- **Rule:** Export the judgment as a **predicate over the value every caller
  already holds**, not as a marker set inside a shared helper's return. A
  marker only reaches the callers that go through that helper, and "all our
  clients use the shared layer" is usually false in the one direction that
  matters.
- **Why:** the rate-limit signal for the ISBN cascade looked like it belonged
  inside `outbound.fetch` — set a flag on the way past, read it at the top.
  Three of the four sources would never have seen it: `openlibrary.lookup`,
  `dnb.lookup` and `hardcover._graphql` call `outbound.acquire` for the pacing
  and then issue `client.get`/`client.post` **themselves**, so they never enter
  `fetch` at all. A marker there would have been structurally unreachable for
  three quarters of the cascade, and the bug would have read as "rate limiting
  is flaky" rather than as "this design cannot work".
  `outbound.is_rate_limited(resp)` instead takes the response each client
  already has, and each one applies it where it holds that response.
- **The corollary that bit twice on the same branch:** the predicate and the
  retry set answer **different questions** and must not be unified.
  `RETRY_STATUSES` asks "is another attempt worth making?" and includes
  502/503/504; `RATE_LIMIT_STATUSES` asks "should the user be told to come back
  later?" and is `{429}` alone. Telling a user their scan was rate-limited when
  the provider is simply down sends them to do the wrong thing. The structural
  pin is `RATE_LIMIT_STATUSES < RETRY_STATUSES`.
- **Evidence:** `40bba94` (2026-08-27, T1 — the predicate and its five pins);
  `3a1593c` (T7 — all four ISBN sources applying it, including the Hardcover
  case where `lookup_by_isbn` never sees a `Response` at all and the callback
  had to be forwarded through `_graphql` on **both** the ISBN-13 attempt and
  the ISBN-10 retry).
- **The rule has a boundary, found 2026-08-28** (plan `provider-outcome-type`,
  `da40f73`..`05671bc`). This entry was quoted *against* returning a result
  type, and that reading is wrong. The predicate rule is about a signal
  computed inside a helper some callers bypass. It says nothing against a
  **client returning its own outcome**, because every caller of a client holds
  its return value by definition — that is the one thing a bypass cannot take
  away. **Confirmed by a second use** (`803c1eb`, 2026-08-29, issue #43):
  `detect_media_type` now returns a `Detection` carrying its own `signal`
  rather than setting a marker, and the judgment it used to compute and throw
  away — that a title names console hardware — reaches both production callers
  because both hold the return. Read the boundary before invoking this entry
  against a design: a function returning its own outcome is the shape this
  rule permits, not the one it forbids. The callback this entry's Evidence describes is gone: the four ISBN
  clients each call `provider_result.classify_response(...)`, which still uses
  `outbound.is_rate_limited` on the response the client already holds. So the
  predicate survives *inside* the classifier; only the callback that carried
  its answer outward was replaced. **Before invoking this entry against a
  design, check whether the callers share the value or merely share the
  helper.** The corollary below is untouched and is the part that still bites.
- **Verify:** both call shapes must still exist, or the clients were unified
  and this entry retires:

```bash
grep -n "outbound.acquire\|outbound.fetch" app/services/*.py
```

- **Status:** documented.

## G61 — When adding a keyword-only argument to a service client

- **Rule:** A new keyword-only parameter with a default is byte-identical for
  real **callers** and a `TypeError` for **test stubs** that pin the signature
  positionally. Grep for hand-written `async def` stubs of the function before
  running the suite, so the resulting red is expected rather than diagnosed.
  Update signatures only — never an assertion body.
- **Why:** the cost is invisible when you reason about the production call
  sites, which is where the plan's "defaulting to `None` keeps every existing
  caller byte-identical" comes from. That sentence is true and it is not the
  question. Adding `on_rate_limit` to three clients on one branch cost **11**
  stub signatures in `tests/test_scan_upc_enrichment.py` for
  `igdb.search_games`, then **29** in the same file for `tmdb.lookup_by_title`
  and `upcitemdb.lookup`. The distribution is lumpy and worth checking rather
  than assuming: the same change across the four ISBN clients cost **zero**,
  because those are all stubbed with `AsyncMock(return_value=...)`, which is
  signature-agnostic.
- **Evidence:** `e93a06a`, `5e4e8df` (2026-08-27) — 40 stub signatures between
  them; `3a1593c` the same day — none.
- **Removing one costs the same, and the *return* shape costs more**
  (2026-08-28, plan `provider-outcome-type`). Deleting `on_rate_limit` from
  seven clients broke every hand-written stub that declared it, in exactly the
  same way; and re-typing those clients' **returns** to `ProviderResult` broke
  the `AsyncMock(return_value=...)` stubs the signature change had left alone —
  the two costs are disjoint, so a change that does both hits every stub in the
  suite. Measured: ~70 stubs across `test_scan_upc_enrichment.py`,
  `test_isbn_scan_quota.py`, `test_items.py`, `test_igdb_auth.py`,
  `test_tmdb_auth.py`, `test_title_search.py`, `test_scan_modes.py`,
  `test_outbound_sites.py`, `test_synopsis.py`. Grep for both before you start:
  the signature grep below, **plus** `grep -rn "AsyncMock(return_value=" tests/`.
- **Sweep the stubs by what they are bound to, never by the literal**
  (2026-08-29, plan `issue-49-search-outcomes`, `a12831e`). Re-typing
  `covers.search_covers` meant rewriting its `AsyncMock(return_value=[])`
  stubs — but `tests/test_covers.py` contains **25** occurrences of that exact
  literal and only 20 of them stub `search_covers`; the other five stub
  `search_cover_by_title`, whose list contract is deliberately unchanged. A
  blanket replace wrapped the *book leg's* return in a `ProviderResult`, which
  `search_covers` then wrapped again, and the doubly-wrapped record blew up
  four call frames away in `payload or []` as
  `TypeError: ProviderResult is not a boolean`. Worse, three of those five
  bind the stub on a **later line** (`search = AsyncMock(...)` then
  `monkeypatch.setattr(covers, "search_cover_by_title", search)`), so a
  same-line grep for the literal reports them as safe. Read the `setattr`
  target, not the `return_value`.
- **Verify:** hand-written stubs are greppable; `AsyncMock` ones need no edit:

```bash
grep -rn "async def _[a-z_]*(.*client" tests/ | head -40
```

- **Status:** documented — not a lint candidate; the suite failing loudly *is*
  the check. This entry exists to make the red expected and to stop anyone
  "fixing" it by widening the production signature to positional.

## G62 — When adding a response branch to `/api/scan`

- **Rule:** Do not set `HX-Trigger` on the response. The card's
  `data-scan-*` attributes are the toast's only input; add `data-scan-detail`
  to the branch's detail line if the toast needs to say something the title
  does not, or `data-scan-error` if the branch's message *replaces* the toast
  rather than extending it (the error arm's equivalent). **Never read a card
  field by CSS class** — the reader matches declared attributes only.
- **A new *status* has more places to reach than the toast.** Four consumers
  classify a scan status, and **three of them treat an unlisted one as an
  error** — so a status added to the router and the card alone renders a
  successful scan in red, three ways:

  | consumer | what it holds |
  |---|---|
  | `static/js/app.js` | `SCAN_OK_STATUSES` / `SCAN_WARN_STATUSES` / `SCAN_INFO_STATUSES`, and `scanCardOutcome`'s flags |
  | `app/templates/scan.html` | the camera overlay's `:class` ternary — the final arm is red |
  | `app/templates/fragments/recent_scans.html` | the `{% elif %}` chain — the `{% else %}` is red, and this row is **persisted**, so a miss stays wrong forever. Also `scan_words`: a status without a word shows its stored key (nine did until `afa9afef`, 2026-12-28; `test_scan_status_lists.py` now fails on one) |
  | `fragments/scan_result.html` | **five** enumerations, not one |

  **Each host also projects the outcome into its own camera overlay.**
  `scanCardOutcome`'s flags reach the overlay only if the host copies them
  into its `scanResult`. Two hosts do this:

  | host | projection | overlay |
  |---|---|---|
  | `/scan` | `static/js/scan.js` builds `scanResult` | `scan.html`'s ternary |
  | `/shelf-fill` | `static/js/shelf-fill.js` builds `scanResult` | `shelf_fill.html`'s ternary |

  A flag the projection does not copy is `undefined`, so its arm never fires.
  `scan.js` dropped `info` until `30a472b` (2026-10-15), so `elsewhere` showed
  red on the camera. `shelf_fill.html` was hard-coded green, so a pending
  periodical card read as a shelved success (plan-review Codex R1,
  `scan-977-periodicals`). Check: `grep -n "scanResult = {" -A6 static/js/scan.js static/js/shelf-fill.js`.

  Grep that fragment for **every** `status ==` and `status in (` before
  editing. Adding to the badge alone leaves the card with no glyph, no title
  and no link — and, worst, the message falls to the `{% else %}` detail arm
  and is emitted as `data-scan-error`, which app.js then prefers over the whole
  assembled toast. The two enumerations a plan is most likely to miss are the
  **title-link list** and the **detail-line list**, because neither is near the
  badge that everyone remembers.

- **The sound follows the same flags (2026-12-16, `b732ef4b`).**
  `static/js/scan-sound.js` holds no status list: it plays what
  `scanCardOutcome` says. `tests/test_scan_status_lists.py` compares the three
  lists with the card's and the history row's colours, so a status added to one
  side only now fails a test. One thing outranks the lists: an item Shelf Fill
  filed without a position is a `warn`, by its `data-shelf-fill-unplaced` mark
  or by the `needsPlacement` argument.

- **Why:** the client handler already toasts all 17 outcomes and is the only
  side that classifies them; a server trigger double-fires on the typed (htmx)
  path and is invisible on the camera (`fetch`) path. Issue #45.
  The class-selector half is issue #50: the handler picked the toast's text
  with `.text-shelf-error:not(span)`, which also matched the empty
  `x-show="copyError"` paragraph inside the `not_found` arm's manual-add form,
  so an unresolvable barcode raised a **blank pill**. A class selector hands
  the toast to any element someone later adds to a card — `copyError` was the
  second such element in this file's short life — and the next one will carry
  text, so it will hijack the toast without looking broken.
- **Evidence:** the seven sites removed on this branch — commit `cc01264`,
  2026-08-27. The last class read replaced by `data-scan-error` — commit
  `08c0212`, 2026-08-28 (issue #50). The four-consumer half is issue #116,
  commit `7d2fb88`, 2026-09-08: the `elsewhere` status was caught in plan
  review before it shipped, and the impl plan still named only three of the
  five enumerations in `scan_result.html`. `tests/e2e/test_scan.py` also
  hard-codes the vocabulary and asserted a *binary* success/warning toast
  type, so a third class needed a third set there too (G78).
- **Verify:** `_toast_header` is called only from the three non-scan routes:

```bash
grep -n '_toast_header' app/routers/items.py app/routers/items_common.py
# expect only: items_common.py (the def), and items.py's manual-add,
# reading-status and delete routes — nothing inside scan_isbn,
# _scan_mode_*, _scan_upc or _scan_upc_game.
```

- **Status:** active — two lint candidates, neither built. (a) `HX-Trigger`
  assignment inside a `/api/scan` code path is mechanically checkable as a
  `make check-*` tripwire. (b) A Tailwind-class selector in `app.js`/`scan.js`
  reading scan-card markup is equally checkable; issue #50 deliberately left it
  unbuilt as speculative on one instance. **Revisit trigger:** a third element
  added to a scan card that a reader picks up by class.

## G63 — When running a gate target in the background, never pipe it

- **Rule:** Launch `make test`, `make test-e2e`, `make checks` and friends
  **unpiped**. A pipe makes the reported exit status that of the *last* stage,
  so `make ... | tail -N` exits 0 on a red gate and the completion
  notification says success. If output must be trimmed, redirect to a file and
  read the file, or use `set -o pipefail`, or check `${PIPESTATUS[0]}`.
- **Why:** the failure is silent in the one direction that matters. A red gate
  that announces itself as green is indistinguishable from a green one until
  someone reads the whole log, and the next steps in a release — the public
  push, the tag that publishes the image — are irreversible. `tail` also
  discards the summary line it was meant to preserve: `make checks` piped to
  `tail -20` kept twenty rows of the licence table and threw away the
  `pip-audit` verdict entirely, so the check was neither passed nor failed,
  just unread.
- **Evidence:** 2026-08-27, twice in one release attempt; **again 2026-08-28**,
  in the 0.23.0 release, with this entry already written — `{ make test; make
  test-e2e; make checks 2>&1 | tail -40; }` reported exit 0 for the block
  because that is `tail`'s status, and the forty captured rows were the licence
  table. `make checks` had to be re-run unpiped to learn anything. The rule
  survives being known; it does not survive being convenient.
  `make test-e2e 2>&1 | tail -25` was reported as "exit code 0" while its
  output contained `make: *** [Makefile:74: test-e2e] Error 1` and
  `1 failed, 182 passed`. Later the same session,
  `make checks 2>&1 | tail -20` reported 0 with the `pip-audit` result not in
  the captured output; the verdict had to be recovered from
  `reports/dep-audit-2026-08-27.txt`.
  **A third time on 2026-08-29** (plan `issue-49-search-outcomes`), in the
  foreground and by the orchestrator that had just read this entry: `make
  checks 2>&1 | tail -25` printed twenty-five rows of the licence table and no
  verdict, so `make checks` was run again unpiped purely to see an exit code.
  Nothing was mis-reported that time — the cost was the **re-run**, and on this
  target that is not cheap: `make checks` carries the network-bound `pip-audit`
  and licence scan, so the two runs took 8m 47s between them, 38% of the whole
  plan's tool time, for one number. Piping a gate target wastes minutes even
  when it does not lie to you.
- **Verify:** the mechanism, in one line:

```bash
(exit 1) | tail -1; echo "pipeline=$?  first-stage=${PIPESTATUS[0]}"
# pipeline=0  first-stage=1   <- the 0 is what a background runner reports
```

- **Status:** documented — not a lint candidate: this is a property of how the
  gate is invoked, not of anything the repo contains, so no `make check-*`
  tripwire can see it. It belongs in the orchestrator's habits, which is why
  it is written down rather than automated.
  **A fourth instance, 2026-09-18** (plan `soft-delete-copies-seam`), by the
  `/run-plan` orchestrator, which had this entry in its own context: every gate
  for T1-T5 ran as `make test 2>&1 | tail -3 && make check-csrf && ...`, so
  `tail` supplied the status and a red pytest would have carried the `&&` chain
  through to a green report. Nothing was mis-reported — the `3457 passed` line
  was visible in each run, and HEAD was re-verified unpiped afterwards — but the
  mechanism was live for five commits, and the shape is new: not a background
  runner and not a trimmed `make checks`, but a **pipe inside an `&&` chain**,
  where the pipe's status silently becomes the chain's guard.
  **Four recorded instances now, across four plans, each by someone who
  could have quoted the rule.** That is the signal that prose is the wrong
  mechanism here. The cheap fix is not a lint but a *habit with a default*:
  when output must be trimmed, `make <target> > /tmp/gate.log 2>&1; echo $?`
  and read the file — one form that is correct for every target, foreground or
  background, instead of a judgement call per invocation.
  **Revisit trigger: FIRED** (2026-09-18, the fourth instance above). The
  prescribed fix — a `make checks-quiet` that tees to a file and exits with the
  real status, so the convenient thing is also the correct one — is **not
  implemented here**: it adds a gate target, which changes the verification
  surface and belongs to a plan of its own rather than to another plan's
  curation step. Raised with Dan at the close of `soft-delete-copies-seam`.

## G64 — When writing a "Test key" button for a new provider

- **Rule:** Do not assume a rejected credential arrives as **401** or **403**.
  Measure what the provider actually returns for a bad key *before* writing the
  status mapping, and put every status it uses into the rejected branch.
- **Why:** the friendly message is the entire point of the button, and the
  generic `f"...returned HTTP {status}"` fallback is indistinguishable from a
  working mapping until someone tries a genuinely bad key. The failure is
  invisible to tests, because the tests are written against the same assumption
  the code was.
- **Evidence:** 2026-08-28, PR #52. `googlebooks.test_connection` mapped
  `401`/`403` to *"Google Books rejected the API key"*. **Google Books answers
  an invalid key with `400 badRequest`** — `"API key not valid. Please pass a
  valid API key."` — so the friendly branch was unreachable and every Test Key
  run in the test drive rendered `Google Books returned HTTP 400`. Truthful,
  and useless to someone who has just pasted a key with a stray character in
  it. Caught by the live drive, not by the review or the gate: both parametrized
  tests asserted `[401, 403, 429]`, the same three the code handled. Fixed in
  `6bc0569`.
- **Verify:** point the check at the live API with a deliberately invalid key
  and read the status, rather than reasoning from what the status *should* be:

```bash
curl -s -o /dev/null -w '%{http_code}\n' \
  -H 'X-Goog-Api-Key: not-a-real-key' \
  'https://www.googleapis.com/books/v1/volumes?q=isbn:9780140328721&maxResults=1'
# 400
```

- **Status:** documented — not a lint candidate: no static check can know which
  status a third-party API picks for a bad credential. It is a measurement, and
  it has to be taken once per provider.

## G65 — When a plan says a template arm is written but unreachable

- **Rule:** Before believing that a state's copy already exists and only needs
  a router change, find out **which top-level branch of the template that arm
  lives in**. `fragments/scan_result.html` is not one card with one notice
  slot: it opens `{% if status == 'not_found' %}` over a whole card with its
  own notice arms, and everything else falls to a second card with a different
  arm set. An `enrich_status` arm in one is invisible from the other, whatever
  the line number says.
- **Why:** the reasoning that produces the mistake is sound right up to the
  end. You grep the template for the state, you find the arm, you read the copy,
  you conclude the work is a one-line router change — and the branch you are
  editing renders the *other* card. The failure is silent in exactly the way
  the notice slot is designed to be: a state with no arm in the reached branch
  renders **nothing**, so the test that asserts a card came back 200 passes and
  the card is quietly missing its explanation.
- **Evidence:** 2026-08-28, plan `provider-outcome-type` (`85dad35`). Both the
  design plan and its impl plan asserted *"the copy is written and the ISBN
  path cannot reach it"*, citing `scan_result.html:211`'s `rejected` arm — and
  four cross-vendor plan reviews read past it. `:211` is in the **added**-card
  branch; `scan_isbn`'s enrichment failure renders the **not_found** card,
  which carried a `quota` arm and nothing else. The router change alone made
  the test go green on `status == 200` and rendered no notice at all. The arm
  had to be added to the not_found card.
- **The corollary, applied in the same commit:** having found one branch's arm
  set incomplete, do not fill it in speculatively. A `no_credential` arm was
  deliberately **not** added, because no branch that renders that card can
  produce the state — the ISBN cascade always runs at least one credential-free
  leg, and both UPC branches project from a product lookup that needs no key.
  Live-looking dead copy is the same defect one step on (G47).
- **Verify:** count the card branches and their arm sets — more than one
  `{% if status ==` at column 0 means the arms are per-branch:

```bash
grep -n "^{% if status\|^{% elif status\|enrich_status == '" \
  app/templates/fragments/scan_result.html
```

  `tests/test_scan_outcome.py::test_every_declared_state_has_a_template_arm`
  does **not** catch this: it greps the whole file, so an arm in either card
  satisfies it. That blind spot is the entry.
- **Half of it is now mechanical** (`3aaea06`, 2026-08-29, issue #43). The
  blind spot this entry describes — `test_every_declared_state_has_a_template_arm`
  greps the whole file, so the *union* of both cards satisfies it — is closed.
  `scan_outcome.NOT_FOUND_ARMS` and `RESULT_CARD_ARMS` declare each branch's
  arm set as the one place that fact is written down, and the test splits the
  template on its single column-0 `{% else %}` and asserts **set equality**
  per branch. Deleting the `quota` arm from the `not_found` card now reddens
  that branch's assertion while the result card's stays green, which is
  exactly the case the old test could not see. Two details are load-bearing:
  the splitter tests `line.rstrip() == "{% else %}"`, because `strip()` also
  matches the three *indented* `{% else %}` arms inside the cards and slices
  at the wrong line; and it asserts exactly one boundary exists, so a second
  card fails loudly instead of mis-slicing silently.
- **Status:** documented. **The corollary is still the live half** — do not add
  an arm to a branch that cannot produce the state. What remains un-linted is
  the reachability direction: "every state a given router branch can *emit*
  has an arm in the card that branch renders" still needs the router-to-card
  mapping, which does not exist. **Revisit trigger** unchanged: a third router
  branch starts rendering `scan_result.html`.

## G66 — When a client's docstring states its failure contract

- **Rule:** That sentence is an assertion about **every exit path**, and it
  goes stale in two directions nothing checks. Before writing or trusting one:
  (a) walk every `return` *and* every unguarded expression that can raise —
  "never raises" is not earned by handling the request if the **parse** is
  still bare; (b) grep for siblings whose docstrings justify their own
  contract by citing this one, because changing this function silently makes
  those sentences false.
- **Why:** the failure is invisible to the whole gate. A docstring is not
  executed, so a wrong one costs nothing until someone *believes* it — and the
  reader it misleads is the next person deciding whether they need a handler.
  Both halves fired in one plan:
  - **The unguarded parse.** `openlibrary._search` was re-typed with the
    transport `except` the plan named, and a docstring saying "Never raises:
    the request is wrapped … so a dead socket answers `transport_failed`
    instead of reaching `search_books`' caller as a raised exception
    (previously an uncaught 500)". `resp.json()` two lines down was still
    bare, so a 200 with a non-JSON body — a proxy login page, a captive
    portal — raised straight past it as the *same* HTTP 500 the paragraph
    claimed to have closed. `lookup` in the same file had wrapped its own
    parse since v0.24.0, with a comment giving exactly this reason.
  - **The cited sibling.** `tmdb.search_posters` justified keeping its
    `[]`-on-anything contract as "matching `search_movies`' existing
    contract". The same commit re-typed `search_movies`, so the justification
    evaporated while the sentence stayed. The honest reason turned out to be
    better anyway: `search_posters` is only ever the *second* leg of
    `covers._tmdb_candidates`, reached after `search_movies` already answered
    `found` with the same key, so a credential it could report as rejected was
    reported one call earlier.
  - **The contract that named the wrong field.** `notify._target`'s docstring
    promised `scheme://netloc` "safe to log", and the design plan above it
    said "scheme and host". Those are not the same string: `netloc` carries
    `user:pass@`, and ntfy documents `https://user:pass@host/topic` for
    authenticated topics, so an operator using one had the credential written
    to `log_entries` — inside `shelf.db` and every backup — on both warning
    paths. The two redaction pins were green throughout: they used a URL with
    no userinfo, so the gate agreed with the docstring rather than with the
    design. **Never recompose a loggable URL from `netloc`; use `hostname`,
    plus `port` when you need it.** The port read is its own trap — `.port`
    raises `ValueError` on a non-numeric or out-of-range port, and `_target`
    is called from inside an `except httpx.HTTPError` arm, so a read outside
    the existing `try` turns a redaction fix into a broken "returns False"
    contract. **The same holds for validation:** a truthy `netloc` is not a
    host — `https://@`, `https://:443` and `https://user:pass@` all pass it
    with `hostname` None. Check `hostname`, read `port` inside a `try`, and
    refuse `@`, query and fragment explicitly (`app/services/identities.py`
    `_check`, diff-review gemini F1, `6eb2670f`, 2026-12-02).
- **Evidence:** 2026-08-29, plan `issue-49-search-outcomes` — `ad12f51` (the
  parse handler and its two pins, one per contract) and `169fb3d` (the
  `search_posters` sentence). Both were caught in orchestrator review of the
  task diff, not by the suite: the gate was green with the false docstrings in
  place, because no test asked for a malformed body and no test reads prose.
  2026-09-03, plan `signing-key-keyfile` — the `netloc` half was caught by the
  `--diff` review leg (copilot F1/F2) *after* the branch was complete, and the
  slip originated in the impl plan's own "Decisions" section, which wrote
  `netloc` where the design said "host". A contract stated twice in two
  vocabularies is a contract with a seam in it.
- **Verify:** the claim and the code still agree — every client that says
  "never raises" wraps its parse, not just its request:

```bash
grep -rn "[Nn]ever raises" app/services/*.py
grep -rn "netloc" app/services/*.py app/routers/*.py
```

  For each hit, read the function's body to the end: a `resp.json()` or a
  field walk outside a `try` is the entry firing. A pin costs one test — feed
  the client `httpx.Response(200, content=b"<html>not json</html>")` and
  assert the outcome rather than the raise.
- **Status:** documented. Not a lint candidate as stated — deciding which
  expressions can raise needs judgement — though the narrower "a function
  whose docstring says *never raises* has a bare `resp.json()`" is
  mechanically checkable and would have caught the first half.

## G67 — When your change adds lines to a module at its size cap

- **Rule:** `tests/test_module_sizes.py` caps 25 files. The ones with the
  least room on 2026-12-24 are `app/services/archive_apply.py` (**1250 of
  1250**), `app/services/archive_reader.py` (698/700),
  `app/services/csv_import.py` (748/750), `app/routers/item_copies.py`
  (397/400) and `app/routers/items.py` (1598/1600).
  `app/routers/items_common.py`, which this entry was written about, has room
  again (820/900). Before scoping work that touches a capped file, read
  `LIMITS` in that test and check the headroom you actually have — and when
  there is none, plan the extraction as part of the task rather than
  discovering it when the suite goes red. The cap's own instruction says where
  the lines should go: *"move domain logic to `app/services/`"*.
- **Why:** it is a tripwire that fires on the change *after* the one that
  filled the budget, so the person who pays is never the person who spent it.
  Two releases in a row landed on this file — v0.25.0 (issue #49) and v0.25.1
  (issue #43) — and both were scoped without anyone reading the remaining
  headroom; #43 finished at exactly 900 with the gate still green, which is
  the worst possible resting place, because nothing signals it. A plan that
  has already been reviewed and had its tasks parallelised is an expensive
  place to discover that a file has to be split first.
- **Evidence:** 2026-08-29, plan `issue-43-hardware-signal`. The T3 run-plan
  note flagged the cap and marked it "carried to the curation step"; the
  curation commit `088d12d` did not mention it, and the diff review
  (`gemini-G67`) raised it independently against the finished diff. Triaged
  `defer` — real, but not a defect on that branch, since the gate was green.
- **Verify:** the headroom on any capped module, before scoping work on it:

```bash
python -m pytest tests/test_module_sizes.py -q   # the tripwire itself
python3 -c "
import re, pathlib
src = pathlib.Path('tests/test_module_sizes.py').read_text()
for path, cap in re.findall(r'\"([^\"]+\.(?:py|html))\": \((\d+),', src):
    n = len(pathlib.Path(path).read_text().splitlines())
    print(f'{n:>5}/{cap:<5} {\"FULL\" if n >= int(cap) else \"\":<4} {path}')
"
```

- **Status:** documented. The cap is already mechanically enforced — what is
  missing is the *warning* before the budget is spent, not the failure after.
  A lint that fails at 95% of a cap would move the signal to the change that
  actually fills it; not built, because a soft cap nobody can silence is its
  own problem.

## G68 — When a guard skips one check, ask which checks it exists to skip

- **Rule:** a predicate that suppresses a lookup because the input is *not the
  kind of thing the lookup is for* has to suppress **every** branch that would
  answer the same question — not just the branch it was written beside. When
  you add a new branch below such a guard, re-read the guard: if its reason
  applies to your branch too, it now has a hole it did not have yet.
- **Why:** the guard reads as correct at the line it sits on, and each new
  branch below it is individually correct as well. Nothing goes red. The hole
  only shows up on an input that reaches the *new* branch — which by
  construction is the input nobody wrote a case for, because the guard was
  supposed to have caught it.
- **Evidence:** 2026-08-30, plan `scan-audio-signal`, diff review
  `gemini-B2`. `_match_title_markers` (`app/services/detect.py:218`) guarded
  only the platform loop with `_is_hardware_title`, so a hardware title fell
  through to the format loop and — as of that plan — the audio loop:
  `PlayStation 5 Wireless Headset CD` filed `cd`/`detected` instead of
  reaching the tier-4 hardware arm. The guard's own comment called the
  platform-only scope "behaviour-preserving", and it was, at the time it was
  written: `PlayStation 5 Wireless Headset DVD` already filed `dvd`/`detected`
  at `9a4bef5`. The audio arm widened the hole by one token without anyone
  looking at the guard. Triaged **defer**, not because it is wrong but because
  the one-line fix (`return None` when hardware) changes issue #43's contract
  for format-tagged hardware titles — that belonged with the roadmap's residual
  hardware shape (ii), not silently inside a release.
- **What the deferral got wrong, and it is the more useful half of this
  entry.** The Status line below used to argue the hole was harmless, because
  "a `cd` verdict declines every provider exactly as `hardware` does" — so it
  would only become a defect once `cd` gained a provider. That reasoning was
  checked against the wrong arm. The **medium** arm decides `video_game`, not
  `cd`, and `video_game` already had a provider: `UPC_METADATA_PROVIDERS` maps
  it to `igdb` (`app/routers/items_common.py:422`), and `_scan_upc` forks on
  `media_type == "video_game"` *before* it ever reads `detection.signal`, so
  the hardware suppression was unreachable on that branch by construction. A
  scanned `PlayStation 5 Wireless Headset CD-ROM` sent a real IGDB request and
  could store another game's title, year and cover. **When you defer a
  guard-scope hole on the grounds that its outcome is harmless, enumerate
  every branch the guard now fails to cover and check the consequence of each
  — not the one that prompted the finding.**
- **Verify:** for each branch under a suppressing guard, feed it an input the
  guard is meant to reject and assert the guard's outcome, not the branch's:

```bash
python3 -c "
from app.services.detect import detect_media_type
for tag in ('', ' DVD', ' Blu-ray', ' CD', ' Audio CD', ' CD-ROM'):
    d = detect_media_type('upc', None, 'PlayStation 5 Wireless Headset' + tag, None)
    print(repr(tag), d.media_type, d.signal)
"
```

- **Status:** **fixed `1193fc3`** (2026-09-01, plan `scan-hardware-residual`).
  `_is_hardware_title` is now the **first statement** of
  `_match_title_markers` and returns `None`, so all four arms are gated and an
  arm added below inherits the guard rather than the hole — nothing can be
  added above it. The Verify script above is the acceptance test and now
  prints `dvd hardware` on every row. Widened once since, through the same
  seam: `75c5b06` (2026-09-01) added `_HARDWARE_BRANDS` as the second half of
  `_is_hardware_title`'s conjunction, and because the predicate is the first
  statement, all four arms and the tier-4 arm moved together — the script
  prints the same for `Sony PULSE 3D Wireless Headset` + tag. The rule
  stays: this entry is kept for the guard-scope question and for the
  deferral error above, not because the instance is live. Not a lint candidate — "which branches does this guard
  exist to skip" is a judgement about intent, and the structural remedy here
  is a test that enumerates the marker tables by introspection
  (`test_no_marker_in_any_table_decides_a_hardware_title`), which grows with
  the module instead of a `make check-*`.

## G69 — When a pin asserts a section's label is *absent* with a bare substring

- **Rule:** Assert on the element, not the words — `>Reading Status</p>`, or a
  `data-testid` — and keep every `<!-- Section -->` HTML marker **inside** the
  `{% if %}` that gates the section. Explanatory notes beside a gate go in Jinja
  `{# … #}`, which is stripped at render, never in `<!-- … -->`, which ships.
- **Why:** the templates mark every block with an HTML comment carrying the
  block's own name (`<!-- Reading Status -->`, `<!-- Hardcover Sync -->`), and
  those comments are part of the response body. A gate wrapped *below* the
  marker removes the heading and leaves the comment, so `"Reading Status" not in
  html` stays red on every page the gate is supposed to clear — and the
  matching positive pin (`"Reading Status" in html`) would have been green
  **with the heading deleted**, because the comment satisfies it. The trap has
  two faces: a negative that cannot pass, which you notice, and a positive that
  cannot fail, which you do not. The existing `"Retry ISBN" in html` pins in
  `tests/test_covers.py` are safe only because no comment carries that string.
- **Evidence:** `0a34c8f` (2026-09-01, plan `item-detail-book-controls`). The
  first draft put the reading-status gate under the marker and wrote the note
  as an HTML comment; three of eight pins failed on the comment text, and the
  fix was moving both markers inside their gates and asserting on the `<p>`.
- **Verify:** an HTML comment whose text is also a rendered label, or an
  absence pin on a bare label, is greppable:

```bash
grep -rn '<!-- Reading Status -->\|<!-- Hardcover Sync -->' app/templates/item_detail.html
grep -n 'HEADING = ' tests/test_item_detail.py    # must read ">Reading Status</p>"
```

  Both markers must sit on the line *after* their `{% if` and the constant must
  name the element.
- **The other face: an absence pin on a phrase the page cannot render at all.**
  Same defect, opposite cause — not a comment that wrongly *satisfies* the
  needle, but a needle nothing can ever produce, so the pin is green forever
  and defends nothing. It arrives when the phrase is lifted from a *code*
  comment rather than from a template. Caught 2026-09-10 (plan
  `issue-123-upc-gate-stub`, T3): the implementation plan specified
  `not_to_contain_text("no TMDb match")` for the scan card's quota arm, and
  "no TMDb match" is written **only** in `app/routers/items_common.py:555` and
  `app/services/scan_outcome.py:8,88`, all three explaining the concept. The
  not_found card has exactly two arms and
  `app/templates/fragments/scan_result.html:54-73` says so in its own comment
  (`rejected` and `quota`); the pin was replaced with `"rejected the configured
  key"`, the real sibling. **Before writing a negative pin, grep the needle in
  `app/templates/` — not in `app/`.** A hit only outside the template directory
  means you are pinning a concept, not a string.
- **The third face, and the one that arrives late: the needle is legitimate
  content the container grew afterwards.** Not a comment that wrongly satisfies
  the needle, and not a needle nothing can render — a needle the template
  renders *on purpose*, in a control added long after the pin was written. The
  pin is correct and green for months, then a feature lands inside the same
  container and it goes red against code that is working exactly as designed.
  **An absence pin must name the element it means, not the container it sits
  in.** "No copy is at this shelf" is an assertion about the copy rows; writing
  it as `not_to_contain_text` over `#item-copies` also covers every `<option>`
  of any picker that block ever grows.
  Caught 2026-09-11 (plan `item-copies-surface`, T4/T6):
  `tests/e2e/test_scan.py::test_inventory_on_a_multi_copy_item_at_a_shelf_holding_none_reports_and_writes_nothing`
  asserted `not_to_contain_text("Elsewhere Hall")` on the whole `#item-copies`
  block to prove an Inventory scan moved nothing. T4 gave that block an
  Add-copy `<select>` listing **every** location, so the audited shelf's name
  now appears inside it whether or not anything moved. Fixed by scoping to the
  copy rows' own location links
  (`copies_block.locator("a").all_text_contents()`), then re-proved against a
  simulated move. Two costs worth noting: the same trap bit the new E2E file
  being written *in the same task*, which worked around it silently rather than
  recognising it; and the subagent that hit the red test attributed it to an
  older commit and left it, when `git checkout main` would have shown in
  seconds that the branch caused it. **A test that is red on your branch and
  green on `main` is yours, whatever its blame line says.**
- **Status:** documented. Lint candidate — "a `not in html` pin whose needle also
  appears verbatim inside a `<!-- -->` in the rendered template" is checkable in
  `scripts/check_test_conventions.py`, but needs a template→test mapping the
  script does not have; noisy until it does. The second face above is the
  cheaper half of that lint and needs no mapping: a `not_to_contain_text` /
  `not in html` needle that appears **nowhere** under `app/templates/` is
  mechanically checkable on its own. The third face is not mechanically
  checkable at all — the needle is legitimate on both sides — which is why the
  rule is about what the assertion is *scoped to*.

## G70 — When an E2E locator can match more than one element and one of them is `x-show`-toggled

- **Rule:** Never disambiguate with `.first` / `.nth()` on a role or text
  locator when a sibling copy of the same label is toggled by `x-show` (or
  `:disabled`). Name the element by its own guard — `button[x-show="bulkLocationVal"]`
  — or by a `data-testid`. The rule holds even when the *visible* copy is the
  one you want: a role locator excludes hidden elements, so which copy is
  "first" depends on whether Alpine has run yet.
- **Why:** Playwright resolves a locator once at the start of an action and
  keeps that element for every retry unless it detaches. Right after
  `select_option`, the location Apply still reads as hidden for one tick, so
  `.first` lands on the always-rendered series Apply (`:disabled="!bulkSeriesVal"`),
  `to_be_visible()` passes on it, and the click retries "element is not
  enabled" for 30 s against the wrong button while the right one is visible
  and enabled beside it. The call log names the resolved element — read it;
  "not enabled" on a button you never disabled is this trap.
- **Evidence:** `a5bae17` (2026-09-01). `test_bulk_move_apply_moves_selected_list_item`
  arrived in `f3a5d05` (PR #75) with `get_by_role("button", name="Apply").first`
  and was red on `main` from the day it landed; the item-detail-book-controls
  run found it as the one E2E failure and it failed 3/3 on `main` too. Probe:
  at T0 after the select the role locator's first was the series button, at
  T+500 ms the location button.
- **Verify:** every `.first` on a role/text locator in the E2E suite is a
  candidate — eyeball each against the template for a duplicate label under
  `x-show`:

```bash
grep -n 'get_by_role(.*)\.first\|get_by_text(.*)\.first' tests/e2e/*.py
```

- **Status:** documented. Lint candidate: `scripts/check_test_conventions.py`
  could flag `.first` on `get_by_role`/`get_by_text` outright, but the suite
  has legitimate uses on unique-per-page labels; noisy until each is named.

## G71 — When a write path starts enforcing an invariant the fixtures already violate

- **Rule:** Scrub the fixtures **first, in their own commit, with no app
  change** — then land the enforcement. And scrub for what the fixture
  *means* as well as for what the rule checks: replace a literal with one
  that keeps every property a test reads from it, and seed the *derived*
  columns the rule will now compute, not only the column it validates.
- **Why:** the suite is built on raw-SQL seeds that bypass every check, so
  it can carry an invariant violation for years and go red the moment the
  app enforces it — and then every failure in the enforcement commit reads
  as "the funnel broke something" rather than "this fixture was never
  valid". Issue #54's value stage found **346 distinct checksum-invalid
  ISBN-13 literals across 49 test files** (`tests/conftest.py`'s
  `_insert_item` default among them), about sixty of which reached a write
  path. Three things the mechanical scrub got wrong, each a shape worth
  knowing:
  - **The replacement changed a property the test read.** "Drop the digit
    after `978`, recompute the check" is lossy for the *registration group*:
    `9783400000000` → `9784000000000` turned a German ISBN Japanese, and
    `national.PREFIX_PROVIDERS` stopped routing it to DNB; two language-
    backfill pins flipped the same way. A fixture literal can be read for
    more than its validity — choose the replacement per test, not per
    formula, wherever a prefix or a substring is load-bearing.
  - **The predicted default already existed.** The plan wrote "replace the
    default with `9780000000002`"; that value was already a distinct, valid
    literal elsewhere in the tree, and the E2E server is session-scoped
    (G34) with `UNIQUE(isbn, media_type)` spanning every file's seeds, so
    the mapping had to be proven injective over the **whole** tree.
  - **Valid is not consistent.** Two archive round-trip seeds carried a
    valid `isbn` and no `isbn10`; the funnel derives `isbn10` on import, so
    the byte-for-byte round-trip broke on a row the validity scan had
    passed. When the new rule *computes* a column, seed it.
- **Evidence:** `ffd3329` (2026-09-02, plan `issue-54-item-value-funnel` T1 —
  the scrub, with the full old→new table in the commit body), `0c103f9` (T3 —
  the enforcement, and the two archive seeds). The Gemini plan review named
  the shape before the run (`gemini-GC1`).
- **Verify — and read this before believing the result.** The script below
  reports **35 checksum-invalid ISBN-13 literals** on `main` as of 2026-09-18,
  so it does **not** currently come back clean and a hit is not by itself a
  regression. The scrub in `ffd3329` fixed the literals that *reached a write
  path*; the survivors are raw `_insert_item` seeds in files the funnel never
  validates (`test_national.py`, `test_abs_public_url.py`,
  `test_manual_cover_url.py`, `test_copies_live_contract.py`, several E2E
  files). They are live debt, not a clean baseline: each one goes red the day
  its seed reaches a validating path. **Use the script as a ratchet — compare
  the count against `main` and require that your branch adds none** — rather
  than as a pass/fail gate. Measured that way on
  `feat/tags-retire-kids-book`: 39 on the branch, 35 on `main`, four new ones
  introduced by new tests and corrected before the branch was finished.

```bash
python3 - <<'EOF'
import re, pathlib, sys
sys.path.insert(0, ".")
from app.services.isbn import validate_isbn13
skip = {"tests/test_isbn.py"}
bad = []
for p in pathlib.Path("tests").rglob("*.py"):
    if str(p) in skip: continue
    for i, line in enumerate(p.read_text().splitlines(), 1):
        for lit in re.findall(r"(?<!\d)97[89]\d{10}(?!\d)", line):
            if not validate_isbn13(lit) and lit != "9780441172710":
                bad.append(f"{p}:{i} {lit}")
print("\n".join(bad) or "clean")
EOF
```

  `9780441172710` is the one literal that is *supposed* to be invalid (the
  probe every refusal pin uses). A hit here is a fixture that will go red
  under the next invariant, or a new negative pin that needs adding to the
  exclusion.

  **Three standing hits are deliberate and are not failures** (re-checked
  2026-09-04): `9788400000000`, `9788500000000` and `9788000000000` in
  `tests/test_national.py:31,35,39`. They exist to pin that the Spanish,
  Brazilian and Czech/Slovak registration groups are *not* routed to SBN —
  the literal is read for its 978-84 / 978-85 / 978-80 prefix and nothing
  else, and `provider_for` never validates a check digit. This is the entry's
  own "a prefix is load-bearing, choose the replacement per test" case, and
  none of the three reaches a write path. Leave them.

- **A checksum-bearing literal in a *plan* is not a checked value either.**
  The `csv-import-boundaries` impl plan (2026-09-04) told its builder to
  "use checksum-valid pairs (e.g. `0441172717` / `9780441172710`)" — and
  that second literal is this file's canonical *invalid* probe, quoted two
  paragraphs up. `0441172717` canonicalises to `9780441172719`;
  `canonical_isbn_pair("9780441172710")` returns `None`, so every dedup
  assertion built on it would have exercised the invalid-ISBN branch while
  reading as a match test. The builder caught it only because the task text
  also said to verify any pair before relying on it. Plans are prose, and no
  gate reads them: run `canonical_isbn_pair` over an ISBN a plan hands you
  before you type it into a test.

- **Status:** documented. Lint candidate — the Verify block above is the
  lint; it needs only an opt-out marker for negative pins to become a
  `make check-*` target. Revisit trigger: an invalid literal reaching a
  write path again, or `upc` validation landing (deferred from #54).

## G72 — When a sync writes a provider's identifier into a user-editable column

- **Rule:** Decide, at the call site, whether the value is the **user's**
  (refuse it with a message) or the **provider's** (pre-clean it, store
  `NULL` on failure, log a warning naming the source) — and never let a
  provider's *different* identifier stand in for the column's own. The
  funnel below is strict either way; dropping versus refusing is the
  caller's decision, stated in a comment beside the call.
- **Why:** `audiobookshelf.py` wrote `metadata.get("isbn") or
  metadata.get("asin")` into `items.isbn` for years. An ASIN is not an
  ISBN, so every audiobook without one carried junk in a column the edit
  form posts back on every save, the duplicate check keys on, and the
  archive exports — and once the write layer validated ISBNs (#54), those
  rows could not be saved from Edit until the field was cleared, and a
  naive sync would have refused every such item instead of syncing it. The
  general shape: a fallback that reaches for the *next best* identifier
  looks like resilience at the sync and reads as corruption everywhere
  else. The two kinds of caller need opposite handling, and the difference
  is not visible from inside the write layer — only the caller knows whose
  value it holds.
- **The consequence to say out loud:** a pre-clean *rewrites history* on
  the next run. Rows whose `isbn` held an ASIN from an earlier sync are
  scrubbed to `NULL` on the next sync (`desired["isbn"]` becomes `None`,
  `changed` is true) and counted `updated`. That is the right outcome and
  it belongs in the changelog and the integrations page, because a user
  who exported an archive before it and restores it after will see the
  ASIN rows reported as "imported without its ISBN".
- **The scrub is now a named exception.** A sync now leaves out a
  field ABS has no value for, so an ISBN is no longer cleared as a side effect
  of always writing it. `clear_isbn` in `audiobookshelf.sync` clears only a
  value that is not a valid ISBN and has an ASIN's shape. A typed ISBN stays.
- **Two-stage flows must pre-clean in both stages.** Archive import plans a
  verdict per row and applies it later; pre-cleaning only `apply_plan` made
  the plan dedupe on the raw ISBN (no match → `create`) and the apply on the
  cleaned one (title match → `update`), so the row landed in `drifted`
  instead of being applied. A dedupe rule two stages share must dedupe on
  the same value.
- **Evidence:** `b40c372` (2026-09-02, plan `issue-54-item-value-funnel` T6
  — ABS, Hardcover, archive; the plan/apply agreement pin
  `tests/test_archive.py::TestPlanAndApplyAgreeOnABadIsbn`), `184bb86` (T5 —
  photo intake's Open Library ISBN), `a8e97a5` (T4 — the title-search ISBN
  in `resolve_missing_cover`). Mechanism in `app/services/item_write.py`'s
  module docstring ("a user's value is refused; a provider's is dropped").
- **Verify:** every provider ISBN site still pre-cleans, and no site reads
  an ASIN into `isbn`:

```bash
grep -rn 'get("asin")' app/ --include=*.py          # must only feed the warning, never isbn=
grep -rn "canonical_isbn_pair" app/services/audiobookshelf.py app/routers/hardcover.py \
    app/services/archive_plan.py app/services/archive_apply.py \
    app/routers/intake.py app/routers/items_common.py | wc -l   # >= 6 (8 at F-3 part 1)
```

- **Status:** documented. Not a lint candidate as stated — which caller is
  a provider is judgement — though "a new `insert_item`/`update_item_fields`
  call site in `app/services/` that passes `isbn=` without a
  `canonical_isbn_pair` in the same function" is greppable and would catch
  the next sync adapter.

## G73 — When a new refusal meets a client that has already discarded its copy

- **Rule:** Before adding a validation refusal to a route, ask **who still
  holds the input if you say no**. If the caller drops its local copy on
  your response — an offline queue, an optimistic UI, a form that clears —
  a bare refusal is not a refusal, it is data loss. Either keep the input
  server-side in a recoverable shape, or return something the client is
  required to render before it discards.
- **Why:** `#54`'s funnel made `/api/store/queue` reject a barcode whose
  check digit fails. `static/js/store.js` marks **every** returned result as
  handled and filters the `localStorage` queue by that map, and there was no
  rendering for the `invalid` status at all — so a misread scan left no item,
  no `scan_log` row, no message, and no queue entry. Store Mode is used
  standing in a shop with no signal; the queue *was* the only record. The
  route's own docstring promised "a queued scan is never lost", and the
  change quietly broke that promise while every test stayed green: the unit
  suite asserted the route's response, not what the client did with it.
- **What makes it invisible:** the refusal is correct in isolation. The bug
  lives in the seam between a server that now says no and a client written
  when the answer was always yes. Nothing in the diff of either file looks
  wrong; you have to read them together. A checksum refusal is also exactly
  the case a *misread* produces, so the new failure mode is common, not rare
  — five rows in a real 1057-item collection carry ISBNs this rule rejects.
- **The general test:** grep the client for the statuses the route can now
  return. A status the server emits and the client has no branch for is the
  whole bug.
- **Found by:** the live pass, not the gate. `make test` and `make test-e2e`
  both passed on the broken commit; `/test-drive` flushed a real two-code
  queue and read `localStorage` afterwards (`qa-issue-54-item-value-funnel.md`,
  Observation 1). This is the argument for driving an offline/optimistic
  surface by hand whenever its server contract changes.
- **Evidence:** `887169e` (2026-09-02) — the route now saves the code as
  `Unreadable barcode — <code>` with `isbn` NULL, returns `unreadable`, logs
  the scan, and `store.js` renders a `#sync-result` count **outside**
  `#queue-section`, which hides itself the moment the flush drains the queue.
  Pinned by `tests/test_store.py`. Same shape, opposite call: the *provider*
  paths in `G72` drop rather than refuse, for this reason.
- **The structural fix, for `/api/store/queue`:** every result now echoes
  the string sent as `code` and carries the row's `owned`, and `store.js`
  indexes and dequeues by them with **no per-status branch** — so a new
  status can no longer be dropped unindexed there, and the status-list grep
  pin was replaced by a server-side contract test
  (`TestStoreQueueContract`). `e188c88` + `054ace7` (2026-11-10). Any other
  route feeding a client that discards its copy should take the same shape.
- **Status:** documented. Partially greppable — a route returning a status
  string with no matching branch in the JS that calls it — but the general
  rule needs judgement about who holds the input.

## G74 — When a lookup endpoint answers with a *list* of records

- **Rule:** A search endpoint returns what it considers **related** to your
  query, not the answer to it. Before mapping fields, decide — and write down
  — which record you are entitled to, and answer "no match" when none
  qualifies. `results[0]` is a guess that looks correct in every
  single-record fixture.
- **Why:** the defect is invisible at exactly the sample size a fixture has.
  Of ten real Italian ISBNs swept against SBN, eight returned one record and
  would have passed a naive `briefRecords[0]` implementation. The other two
  are the whole entry: for ISBN 9791221200454 the first record carries **no
  author** and the year 2025, the exact-ISBN record one along carries
  "Stevenson, Steve" and 2022, and two further records answer a **different
  ISBN entirely** (978-88-418-6255-1, years 2010 and 2015). Taking `[0]` files
  an Italian book with no author and a year three out — silently, with a green
  suite.
- **The escalation that makes it worse:** a national provider answers *first*
  in the cascade and short-circuits it, so it is claiming authority. A
  confidently wrong publisher and year is worse for the user than the thinner
  record they would have got from Open Library, because nothing tells them to
  look. Prefer `no_match` and let the cascade run.
- **Two ways the pin fails to catch it**, both worth writing into the test:
  - **Asserting the request instead of the stored fields.** A test that checks
    the query URL passes against every candidate record, including the wrong
    one. Assert `authors` and `publish_year`, not the params (this is **G45**'s
    "assert the stored fields" one layer out, and **G31**'s "which branch does
    your pin land in").
  - **A single-record fixture.** Commit a real multi-record payload, and one
    whose records *all* carry a different identifier than the one queried —
    that second fixture is what proves the filter answers `no_match` rather
    than storing a related edition.
- **Compare identifiers normalized**, not raw: SBN spells the identifier both
  hyphenated and unhyphenated **within one response** (G26).
- **Evidence:** `bfce266` (2026-09-02, plan `issue-55-sbn-provider`).
  `sbn._select_record` keeps only exact-ISBN records, takes the first with a
  non-empty author, else the first, else `None`. Pinned by
  `tests/test_sbn.py::TestSbnLookup::test_multi_record_picks_the_exact_isbn_author_bearing_record`
  and `...::test_records_all_carrying_another_isbn_are_no_match`; mutating the
  selector to `records[0]` reddens both. The issue's own proposal and the reply
  posted on it both specified `briefRecords[0]`, so this was the *default*
  reading of the payload, not an unlikely slip. `dnb.lookup` solves the same
  problem differently — it loops until a record has a usable title — because
  MARC records for one ISBN are editions of one book; choose per source rather
  than copying either.
- **Verify:** every client that picks one record out of a provider's result
  list has decided which one it is entitled to. Read each hit and check for a
  filter or a loop condition above it, not a bare index:

```bash
grep -rnE '= (results|items|records|briefRecords|docs|hits)\[0\]' app/services/*.py
```

  Four hits are expected as of 2026-09-02 and are **not** this entry firing:
  `tmdb.py:85` (`movie = results[0]`), `covers.py:300` (`hit = results[0]`),
  `upcitemdb.py:170` (`item = items[0]`) and `googlebooks.py:65`
  (`info = items[0]...`). Each indexes a **relevance-ranked search** or an
  **exact-identifier query**, where the first element is what the provider
  means by "the answer". SBN's `briefRecords` is neither — it is "records we
  consider related to your query" — and that is the distinction to establish
  for any new source before writing the mapping. A fifth hit means a client
  made the choice without stating it.

- **Status:** documented. Not a lint candidate — whether a list is "candidates"
  or "the answer" is a property of the upstream API, not of this repo's source.


## G75 — A provider's own cover URL can carry someone else's credential

A metadata record often ships an image URL alongside the bibliographic
fields, and the obvious move is to feed it straight into the cover pipeline.
Check what is *in* the URL first.

SBN's `briefRecords[].copertina` looks like a plain cover link:

```
http://covers.librarything.com/devkey/fd11eebee79ccfcfe2f17d34a92e1011/small/isbn/9788842092995
```

That path segment is a **LibraryThing developer key issued to ICCU**, exposed
because the endpoint was reverse-engineered from their mobile app. Using it
would mean Shelf issuing requests against a third party's credential — billed
to them, revocable without notice, and not ours to spend. The design dropped
the rung: **SBN contributes no cover source**, and Italian books are covered
by the existing Open Library and Amazon rungs like everything else.

- **The trap is that it works.** Nothing fails, no test goes red, and covers
  arrive — until the key is rotated, or its owner notices the traffic. This
  reached an issue comment as a shipped promise before the design caught it
  (#55, corrected on close).
- **What to check on any new provider's image URL:** an opaque path segment
  that is not an identifier you sent, a `key=`/`devkey`/`apikey` parameter, or
  a host belonging to neither the provider nor the work. Any of the three
  means the URL is not yours to call.
- **Where this bites next:** the other national library catalogues (BnF, BNE,
  KB, Libris, Finna, NB, BN, NDL, NLI). Several front the same commercial cover
  services. Ask the question once per provider rather than assuming SBN was
  special.
- **Evidence:** `bfce266` / plan `issue-55-sbn-provider` (2026-09-02).
  `app/services/sbn.py` parses `copertina` nowhere; `docs/architecture.md`
  states the covers cascade is unchanged so a reader does not go looking.
- **Status:** documented. Not a lint candidate — no grep can tell an
  identifier from a credential in a URL path.

## G76 — Redacting your own log line does not close the leak if a library logs the same URL

`notify._target` was written with care: it strips the path, the query and the
userinfo, and logs the exception's *type* rather than its string. One line
below it in the same container log, `httpx` logged the whole URL of the same
request — username, password and topic path — because `httpx` logs every
request that receives a response at INFO. The careful line and the leaking
line sat adjacent.

- **The redaction control was working, and covered the wrong half.**
  `RedactQueryFilter` was installed on the `httpx` logger and had run: it
  blanked `token=` to `***` in the very line that carried the credential in
  its path. A filter over a URL can only reach the part it can name, and ntfy
  and Discord both carry their secret in the **path**, where no filter can
  know which segment is the secret. `https://ntfy.sh/secret-topic` has no
  userinfo at all and the topic *is* the password.
- **The success path leaked more than the failure path.** `httpx` logs on
  every request that gets a response, so a *working* authenticated topic wrote
  its credential on every send, while a notification that failed to connect
  logged nothing from `httpx`. Testing the error path — the intuitive thing to
  test for a redaction fix — sees the safe case.
- **What to check whenever you redact a log line:** who else logs this same
  request. Enumerate the loggers, not the call sites. Shelf's own handler is
  attached to the `app` logger and not to the root, which is why the leaking
  record never reached `log_entries` and the database — a containment that was
  luck rather than design, and is the only reason this was a stdout problem
  rather than a backup problem.
- **The fix is the logger's level, not another filter.** `httpx` has exactly
  two log call sites, both `logger.info`, and emits nothing at warning or
  error, so raising that logger to WARNING drops the leaking line and nothing
  else. The filter stays installed as defence in depth. Accepted cost: `docker
  logs` no longer carries a line per outbound request. If that trace is wanted
  back, re-add it in `outbound.py`, which already knows the host.
- **Evidence:** `0b1d1c0` / plan `signing-key-keyfile` (2026-09-03). Found by
  `/test-drive` on the live instance, **after** a cross-vendor `--diff` review
  had already read the same code and passed it: the review saw `notify.py` and
  judged the redaction correct, which it was. Only a running container shows
  what a *second* logger writes beside it. `SECURITY.md` and
  `docs/architecture.md` had already been edited by this same plan to claim
  the leak was closed, so the docs were false for four commits.
- **Verify:** no logger below the app's own emits a URL.

```bash
grep -rn "getLogger" app/main.py app/log_handler.py
docker logs shelf-dev 2>&1 | grep -iE "https?://[^ ]*@|HTTP Request:"
```

  The second command must return nothing after a scan and a **Send test** on
  the Lending card.
- **Status:** documented. Not a lint candidate — a third-party logger's level
  is not something a grep over `app/` can see.

## G77 — When a refactor routes an existing call through a new helper

- **Rule:** Diff the **call**, not the shape around it. "Behaviour-preserving
  refactor" and the code sample a plan hands you are two separate claims, and
  the sample is the one that can be wrong. Before replacing a call site, read
  the original's argument list and confirm the replacement passes the same set.
  **An argument being in scope is not evidence it was being passed.**
- **Why:** the change is invisible to a green gate. Plan `intake-media-lookup`'s
  T2 was to route both UPC metadata ladders through a new
  `title_lookup.lookup_by_title`, and its work text wrote
  `platform=platform` into the game ladder's lambda. `platform` *is* a
  parameter of `_scan_upc_game` and reads as obviously correct — but the
  `search_one_game` being replaced called
  `igdb.search_games(query, igdb_id, igdb_secret, client, limit=1)` and never
  forwarded it; `platform` was read only by the insert further down.
  `igdb.search_games` appends `where platforms = (…)` whenever the slug is in
  `PLATFORM_IDS`, so the sample would have added a platform filter to a search
  that has never had one, turning hits into misses on the UPC scan path. **No
  test covers that filter**, and the task's own acceptance — *"the `rejected`
  and `.found` arms stay byte-identical"* — would have been satisfied while
  behaviour moved underneath it.
- **The tell:** a task that calls itself behaviour-preserving *and* hands you
  new keyword arguments is contradicting itself. Believe the adjective, check
  the sample.
- **Evidence:** `7a1b5ec` (2026-09-03, plan `intake-media-lookup` T2).
  Resolved by not forwarding it, with the reason in a two-line comment at the
  call site so the next reader does not "fix" the omission.
  **That specific decision was reversed on purpose by #191** (`0a962c3`,
  2026-11-24): the game scan now forwards `platform` — filtered pass first,
  then unfiltered — and the call-site comment says so. The rule stands; the
  example is history.
- **Verify:** judgement. When a task says behaviour-preserving, read the
  original call and compare argument lists — not the surrounding structure:

```bash
git show main:app/routers/<file>.py | grep -n -A 6 "<the call being replaced>"
```

- **Status:** documented. Not a lint candidate — only the plan knows which
  calls it meant to preserve.

## G78 — When you add a field to a response that a hand-written test fixture also models

- **Rule:** Grep the E2E fixtures for hand-written copies of that response
  shape and decide, per copy, whether it carries the new field. A fixture
  written before the field existed keeps passing, and any template arm keyed on
  that field renders **nothing** — `x-show="a.lookup === 'declined'"` against an
  `undefined` is `false`, not an error.
- **Why:** the loss is coverage, not a failure, so nothing reports it. Plan
  `intake-media-lookup`'s T6 added two `x-show` arms keyed on a new `lookup`
  field in `/api/intake/confirm`'s `added[]` entries. Two of the three E2E
  confirm round-trips fulfil `CONFIRM_OK` (`tests/e2e/test_intake.py:898`), a
  hand-written dict that predates the field, and neither asserts a marker — so
  both stayed green and **no E2E test renders either new arm**. The suite
  reported 210 passed while the new UI state had never been drawn once.
- **The distinction from G65**, which is the adjacent trap: G65 asks whether
  the arm sits in a **branch** the render can reach. This asks whether anything
  in the suite ever supplies the **data** that switches it on. An arm can be in
  exactly the right branch and still never render, and the two failures look
  identical from the outside — a green suite and a blank space.
- **Evidence:** `1c417b3` (2026-09-03, plan `intake-media-lookup` T6). Left as
  it stands **deliberately** — that design routes render confirmation to the
  test drive and forbids editing the E2E suite — but recorded so the next
  reader does not mistake a green E2E run for evidence about the new arm.
- **Verify:** after adding a response field the UI keys on, read every
  hand-written response literal in the E2E suite:

```bash
grep -rn '"added":\|"ok": True' tests/e2e/ | head
```

  Each one either carries the new field or is a deliberate omission; there is
  no third answer.
- **Status:** documented. Not a lint candidate — whether a given fixture
  *should* carry a new field depends on what that test is for.

## G79 — A docs task edits the section the change is "about" and leaves the rest of the page contradicting it

- **Rule:** After changing behaviour a page documents, re-read that page **end
  to end** — its opening paragraph and its step-by-step walkthrough, not only
  the section whose heading matches the change. Then grep the whole docs set
  for the *other* copies of the same claim.
- **Why:** a docs task is written against the feature, so it finds the section
  named after the feature. The intro and the walkthrough describe the same
  behaviour in passing, under headings that name something else, and they are
  the two parts a user actually reads. Plan `intake-media-lookup`'s docs task
  (`2d61c33`) correctly rewrote `docs/user-guide/photo-intake.md`'s
  **Limitations** section to describe the new TMDb/IGDB lookup and the
  `declined` state — and left the page's own intro (`:6-8`) and its step-4
  **Confirm** walkthrough (`:58-66`) still saying the Done panel's only failure
  state is "found no metadata at all". The page shipped **contradicting
  itself**, through the design's `## Docs impact`, the impl plan's docs task,
  the plan review, the diff review and the full gate — none of which read a
  Markdown page for internal consistency.
- **The duplicate-copy half:** the same release left `DOCKERHUB_README.md`
  untouched, whose Features bullet and provider table are hand-maintained
  copies of `README.md`'s. `README.md` itself carries the Photo Intake bullet
  **twice** (Why Shelf? and Scanning and Metadata); only the first was updated.
  Grepping for the *claim* rather than editing the page you thought of is what
  catches these.
- **Evidence:** caught at `/release` step 4b for 0.31.0 (2026-09-03) by the
  delegated docs survey, which was asked to report what every page in the map
  currently says rather than to check the pages the changelog named. Seven
  pages needed edits; two of them (`photo-intake.md`, `DOCKERHUB_README.md`)
  were pages the branch had already been asked to handle. Fixed in `76c7c31`.
- **Verify:** for the page the change is about, read it whole. For the claim,
  sweep the set — a distinctive phrase from the old behaviour, not the feature
  name:

```bash
grep -rniE 'no metadata|title-only|books-only' README.md DOCKERHUB_README.md docs/
```

- **The third half, and it is the plan's fault rather than the builder's:**
  **a docs task briefed with a line range cannot see the adjacent copy.** A
  `## Docs impact` bullet that says `docs/user-guide/items.md:121–133` tells
  the builder where to look, and looking there is the whole of the trap. On
  2026-09-17 (plan `issue-87-legacy-isbn-edit` T3, `1999fd3`) the design plan
  named `:128–133`; the paragraph at `:121–127` stated the same claim
  unconditionally — "The ISBN is checked when you save… **nothing else on the
  form is saved** — correct the ISBN or clear the field and save again." The
  builder rewrote the named paragraph, re-read the page as this entry
  instructs, and reported "no internal contradictions" while the page
  contradicted itself **one paragraph apart**. A line range is a strong enough
  anchor to defeat a general instruction to read the whole page: the reader
  arrives already believing they know where the change lives.
  **So write `## Docs impact` as the claim to fix, not the lines to edit** —
  "the page says an invalid stored ISBN blocks the save; it no longer does",
  not a span. The line number belongs in parentheses as a convenience, never
  as the specification. This is G79 applied one level up, to the plan instead
  of to the page.
- **The seam is usually the fix.** Both paragraphs above were correct once the
  change's actual distinction was named: *a value you change* is checked, *a
  value you leave alone* is kept and marked. A docs task that finds itself
  adding a qualification to one paragraph should check whether the paragraph
  before it needs the same one — a behaviour change that splits a rule in two
  rarely leaves the surrounding prose whole.
- **The fourth half: a number you just corrected is read by the clause after
  it.** 2026-09-20, plan `ci-restamp-on-main` T2 (`84031a2`). The task added a
  fifth CI job and correctly changed `docs/development.md`'s "**CI runs four
  jobs**" to "five" — and left the rest of that same sentence reading "and
  **two** of them behave differently on a pull request than on a push to
  `main`". Three do now; the new job is push-only. This is not an adjacent
  *copy* of the claim, which is what the halves above train you to hunt, so
  hunting for copies does not find it: it is a **second number derived from the
  first**, inside the sentence already being edited, and the edit's own success
  is what makes it easy to walk past. **When you change a count, re-read the
  whole sentence and the paragraph under it for anything computed from it** —
  totals, "two of them", "either", "both", "all three", "the latter".
- **Status:** documented. Not a lint candidate — no checker can tell a stale
  claim from a correctly scoped one. The countermeasure is the survey-then-
  decide split in `/release` step 4b: one pass reports what every page says,
  a second decides what each should say. The plan-side countermeasure is the
  claim-not-a-line-range rule above, which `/design-plan` and `/impl-plan` can
  apply for free.

## G80 — The README test-count badge is part of *every* task's gate, not the docs task's

- **Rule:** Any task that adds or deletes tests runs `make badges` and commits
  the restamped `README.md` **in its own commit**. A plan may not park the
  restamp in a later docs task.
- **Why:** `make badges` looks like a release-time cosmetic, so plans schedule
  it with the other generated-file chores. But the check has a *test*
  (`test_readme_badges_are_current`) and that test runs inside `make test`,
  which is the first line of the verification gate after every task. So the
  moment a task adds a test, that task's own gate goes red on a file the task
  was never scoped to touch, and the builder either edits out of scope or
  reports a red gate. Neither is the plan's intent.
- **Evidence:** plan `csv-import-boundaries` (2026-09-04) assigned `make
  badges` to its docs task T3 and named only `app/routers/items_csv.py` and
  `tests/test_csv_roundtrip.py` in T1 and T2. Both builders hit the badge
  failure and both restamped `README.md` anyway (`a97b4a4` 2587→2590,
  `aea6d92` 2590→2596); by the time T3 ran, `make badges` reported "already
  current" and the docs task's own acceptance line was dead. The plan's
  reasoning was explicit and explicitly wrong — "T1/T2 added tests;
  `make check-badges` is in `checks-fast`" — true, and irrelevant, because
  `make test` gets there first.
- **The planning fix:** a task that adds tests lists `README.md` in its files
  and `make badges` in its work. The docs task restamps only if it is the
  first task to change the count.
- **Verify:** the badge check is inside the unit suite, not only the lint —

```bash
grep -rn "badges_are_current" tests/
grep -n "check-badges\|stamp_test_badges" Makefile
```

- **Status:** documented. Not a lint candidate — `make check-badges` already
  catches the drift; what no checker can see is a *plan* assigning the
  restamp to the wrong task.

## G81 — When early-returning guards become arms that set a shared variable

- **Rule:** Converting `if A: … return X` / `if B: … return X` into one block
  that sets a carried-out `existing` changes the control flow **twice**, and
  the two changes pull in opposite directions. The second arm must not
  overwrite the first arm's hit (`if not existing and B:`), and it must still
  *run* when the first arm missed (`if`, **never** `elif`). Write the guard
  as `if not existing and B:` and pin **both** halves — one test per wrong
  spelling, because neither wrong spelling fails the other's test.
- **Why:** early `return`s hide two behaviours inside one shape. A `return`
  ends the request, so the second `if` reads as "only reached when the first
  found nothing" — it is simultaneously an exclusion *and* a fall-through, and
  a refactor to a shared variable has to reproduce both on purpose. Fix one and
  you break the other:
  - **A bare second `if`** loses the exclusion: arm B's `None` overwrites arm
    A's hit, and the route inserts the duplicate it was guarding against.
  - **`elif`** loses the fall-through: arm B never runs when arm A was tried
    and missed, so a request carrying a *missing* A-key and a *matching*
    B-key sails past the guard.
- **This is the trap that ate a review and its own fix.** On issue #83's plan,
  a cross-vendor plan review (Antigravity/gemini, filed blocker `gemini-R1`)
  correctly caught the overwrite in the plan's task text before any code
  existed, and proposed `elif not existing and isbn:`. Triage confirmed it, the
  plan was amended, and the amendment introduced the mirror defect: on
  `main`, `add_hardcover_to_shelf` checked `hardcover_book_id` and then **fell
  through** to `isbn`, which is how a barcode-scanned row (an ISBN, no
  `hardcover_book_id`) is recognised when the same book is added again from
  Hardcover search — both fields sent, the id missing. Under `elif` that
  request reached the insert and raised an uncaught
  `UNIQUE(isbn, media_type)` IntegrityError: a **500** where the duplicate
  body belongs. Caught at `/run-plan` only because the reviewer's rationale
  ("a hit from the first arm survives a miss from the second") was checked
  against the original control flow rather than transcribed.
- **The tell:** a proposed one-word fix to a control-flow keyword. `elif`,
  `and`, `or` and an early `return` all encode a *pair* of decisions; a review
  finding that names one of them has, by construction, said nothing about the
  other. Read the original for both.
- **Evidence:** `af6b7a7` (2026-09-05, issue #83 T4). Five tests on the route,
  two of which exist only for this: the two-arm overwrite case (seed an
  A-match, send A **and** a non-matching B) and the fall-through case (seed a
  B-match with no A, send a *missing* A **and** the matching B). Mutation-
  checked both ways — a bare `if` reddens only the first, `elif` reddens only
  the second, and the single-arm tests stay green under both.
- **Verify:** judgement, but the shape is greppable — a guard block whose arms
  assign a shared name rather than returning:

```bash
git grep -n "elif not existing\|elif existing" -- app/routers/
git grep -n -B 2 "if existing is None:" -- app/routers/
```

  Every hit: check what the pre-refactor code did when the first arm *missed*.

- **Status:** documented. Not a lint candidate — only the original code knows
  which arms were meant to fall through, and after the refactor that
  information exists nowhere but its own tests.

## G82 — When a test asserts how many toasts a page raised

- **Rule:** Do not count them in the DOM. `showToast` deletes its own element
  after 3 s, an error after 8 s (`static/js/app.js`), so any read of `#toast-container` is a
  read of *what has not been removed yet*, not of what was raised. Record the
  appends instead: a `MutationObserver` installed through
  `page.add_init_script` **before the first navigation**, filtered on the
  toast text you actually mean.
- **Why:** the failure is silent in the direction that matters. A page that
  raised two toasts a tick apart and a page that raised none both read **0**
  once the timers have run, so a "at most one toast" pin passes on the page it
  was written to catch. Two further traps sit on top of it:
  - **`#toast-container` is a shared channel.** `app.js` raises its own toasts
    for real scan and intake outcomes, so a raw append count on a page that
    also drives one of those actions over-counts — measured 3 where 1 was
    meant, on the `/scan` arm. Filter added nodes on the exact copy string.
  - **Attach the observer to `document`, not to the container.** A
    `requestAnimationFrame` poll waiting for `#toast-container` to exist loses
    the toast on a light page: on `/browse` the component-load guard's own
    `notify()` beat the first animation frame, so the observer attached after
    the append and reported 0 — while heavier pages happened to pass, which is
    the worst shape of flake. `document` exists the instant an init script
    runs; observe it with `subtree: true`.
- **Evidence:** `e277f92` (2026-09-06, plan `alpine-component-load-failure`
  T2), whose contract is "one toast per page however many scripts were lost
  and however many swaps landed" — unprovable by DOM presence. Both traps
  above were hit while writing it, in that order.
- **Verify:** the self-removal is still what makes a presence check unsound —
  a hit here means the trap is live:

```bash
grep -n "el.remove()" static/js/app.js
grep -n "__guardToastAppends" tests/e2e/test_component_load_guard.py
```

- **Status:** documented. Not a lint candidate — a checker cannot tell a
  presence assertion that means "is one visible now" (legitimate) from one
  that means "how many were raised" (unsound).

## G83 — When an E2E test waits after a click

- **Rule:** `element.click()` then `page.wait_for_load_state("networkidle")`
  does not wait for what the test means. Playwright resolves
  `wait_for_load_state` immediately when the page has already reached the
  state, and right after a click it usually has — because the request the
  click starts may not have been **issued** yet. So the wait returns at once
  and the assertion races whatever the click began. Arm the waiter **before**
  the click, and pick it by **what the following assertion reads**, never by
  what the click fires:

  | the assertion reads | the waiter |
  |---|---|
  | nothing in flight — the click makes no request | delete the wait; the `expect(...)` calls after it auto-retry |
  | the new document | `with page.expect_navigation(): click()` |
  | the response, or the DB behind it | `with page.expect_response(<predicate>): click()` |
  | a swapped HTMX fragment | `with page.expect_response(lambda r: "/api/search" in r.url): click()` |

  A `networkidle` wait after a `goto()` is the documented use — 166 of the 191
  in the suite — and stays legal. Only the adjacency to a click or a press is
  not. Sibling of **G21**, which governs *how* to poll page state under the
  CSP where this governs *what to wait for* after a click; the same script
  enforces both.

- **Why:** three things make this survive review.
  - **`wait_for_url` is not the fix, and it looks like one.** Eight of the
    twelve class-B sites POST from `/settings` to a handler that redirects
    **back to `/settings`**. The page is already at that URL, so
    `wait_for_url(".../settings")` matches the *current* document and returns
    immediately — the same defect one layer along. `expect_navigation` waits
    for a navigation *event*.
  - **Mechanism and assertion disagree, at two sites out of twenty-five.**
    `test_bulk_actions.py` fires an Alpine `fetch` *and* a `location.reload()`,
    but its assertion reads the **database**, so the response is the whole
    contract and the reload is irrelevant. The delete test in
    `test_item_crud.py` (removed 2026-12-24; `test_trash.py` has the same
    shape) fired HTMX, but the DELETE answers 200 with a body and the
    navigation is a *second*, JS-driven step (`goto-browse` in
    `static/js/app.js`), and its assertion read `page.url` — so it needed
    `expect_navigation`, not `expect_response`.
    Classifying by mechanism gets both of these wrong.
  - **A wrapper helper would re-introduce the bug.** `click_and_wait(...)`
    reads as "click, then wait", which is exactly the defect written to look
    like the fix; and taking the class as an argument leaves the decision at
    every call site anyway, one indirection further from the assertion it
    protects. The rule is what is shared — this entry and
    `docs/development.md` — not a function.

- **An `HX-Redirect` navigation needs its URL named.** A bare
  `with page.expect_navigation():` around a click whose reply is a 204 with
  `HX-Redirect` resolved on an earlier navigation, and the next line read the
  old URL. Pass `url=re.compile(r"/item/\d+")` (or whatever the redirect
  names). Hit by `tests/e2e/test_browse_random.py`, `17cf987d`, 2026-12-20.
- **Evidence:** two flakes found by accident on unrelated branches before
  anyone went looking: `tests/e2e/test_bulk_actions.py` (fixed inside community
  PR #79, later closed unmerged, so the fix never reached `main`) and
  `tests/e2e/test_csv.py::test_csv_import` (`dbcac66`, which also cut that
  file's runtime from **36s to 6.7s**, because the old path paid a timeout on
  every green run). Swept branch-wide on `feat/e2e-wait-discipline`
  (2026-09-06): **25 sites across 11 files**, and the suite's total E2E wall
  clock fell 541s → 534s with `test_settings.py` alone dropping 17.4s → 13.3s.

  Per-class latency proofs, delay 1500 ms, one representative site each:
  - **C, D and E are red on the old shape and green on the new.** Sharpest is
    E: `networkidle` *did* wait the full 1.544s for the delayed DELETE, and
    `page.url` was **still** `/item/1` — the JS navigation had not run. Waiting
    for the response is not enough however patiently you wait for it. C's old
    shape returns in **29 ms** with the row unmoved; D's in ~10 ms with the
    **pre-swap** grid still on screen.
  - **B is redundant post-click cleanup, not a race repair** — green both
    ways. Playwright 1.52 (pinned in `requirements-dev.in`) documents `click()` as
    waiting for a navigation it *directly initiates*, and the measured
    baseline click alone spans 1.560s against the 1500 ms delay. The pre-armed
    `expect_navigation` keeps the intended event visible in the test; it does
    not repair a race that a plain form submit has.
  - **A's proof is the inverse**: `page.on("request")` across the settings tab
    click records `[]`, so there is genuinely nothing to wait for.

  **Two traps in proving this, both hit while doing it.** First, delay the
  **issuance**, not the response, or you are not testing the race: a
  `page.route` handler that sleeps leaves the request already in flight, so
  `networkidle` observes it and the old shape passes — which is how class C
  read green under the first instrument. Second, do not measure through
  `expect()`: it auto-retries and will rescue the broken shape, reporting green
  for the wrong reason. Read the DOM or the DB directly at the instant the
  waiter returns.

- **And the predicate has to match the URL the browser actually requests.**
  HTMX serialises a form's fields as a **query string** on `hx-delete` (and
  `hx-get`), not as a body the way it does for `hx-post` — so a Remove button
  that sits inside the edit form issues
  `DELETE /api/items/7/copies/12?condition=Fine&…`, and a predicate written
  `r.url.endswith("/copies/12")` never fires. The wait then times out 30 s
  later pointing at the click, not at the predicate. Split the query off
  first: `r.url.split("?")[0].endswith(...)`. Hit twice on 2026-09-11 (plan
  `item-copies-surface`, T6), once while writing the test and once while
  mutation-proving it.
- **Verify:**

```bash
make check-tests
```

- **Status:** linted — `make check-tests`.

## G84 — When you change where a route lands

- **Rule:** changing a redirect target is never a one-line change. Grep for the
  old path, then sort every hit into **two** piles, because they need opposite
  fixes:

  | the site | what it means | the fix |
  |---|---|---|
  | *waits* for the old path (`wait_for_url`, `to_have_url`, `assert location ==`) | it only wanted "login finished" | point it at the new path |
  | *relies on being* at the old path — reads a page-scoped global, clicks a control that page owns, asserts on its DOM | it wanted that specific page and got it by luck | **navigate there explicitly**, and leave the assertion alone |

  A grep finds both piles and cannot tell them apart. The second pile is the
  dangerous one: those tests were passing for a reason that was never written
  down.

- **Why:** measured on 0.37.1, which moved the post-login landing page from
  `/browse` to `/`.
  - **First pass — 217 errors in 102s** (a full run is ~530s). Three
    `tests/e2e/conftest.py` fixtures wait for `/browse` after submitting the
    login form, and every other E2E file depends on them, so one stale URL
    took down the suite at fixture level. A cascade this total is a *fixture*
    signal, not 217 bugs: read the run time before reading the failures.
  - **Second pass — 4 failures out of 225,** all in the second pile.
    `test_js_stack_boots_under_csp` asserted
    `typeof window.browsePage == "function"` immediately after login;
    `browsePage` is registered by `browse.js`, which loads only on `/browse`,
    so it read `undefined` on Home. That assertion had never been testing what
    it claimed — it passed because login happened to land on Browse.
    `test_browse.py::_login_with_seeded_storage` returned a page all three of
    its callers treated as being on Browse, and its docstring said so.
  - **15 post-login waits across 12 files** is the scale to expect. Find them
    by requiring `button[type=submit]` within the preceding few lines rather
    than by matching the URL alone — a hand-written pattern missed five of
    them, and `test_nav.py:290` is a genuine "Back to collection" click that
    must *not* be rewritten.

- **The cheaper shape, if you are writing a new login helper:** wait for "not
  `/login`" rather than for a specific destination. Every helper in this suite
  hard-codes the landing page, which is why moving it cost twelve files.

## G85 — When an importer catches a per-record exception and carries on

- **Rule:** validate a record **completely, before its first write** — and
  then still write it inside a per-record `SAVEPOINT`, with every per-run
  cache, counter and warning rolled back with it. Catching the exception per
  record is not a rollback: the enclosing transaction commits everything
  written before the raise, so a violation found on the *second* of a record's
  rows leaves the first one — and the record, and its tags, and any row a
  get-or-create made for it — permanently in the database, while the report
  tells the user that record failed. The archive importer now does both: each
  record runs in `SAVEPOINT archive_record` (`archive_apply.ImportRun.savepoint`,
  under the import's `BEGIN IMMEDIATE`), and `ImportRun.mark()`/`rewind()`
  restore the counters, `deselected`, `errors` and the tag, borrower and
  location caches; the record's `id_map` entry and cover wait for `RELEASE`
  (`archive_apply._land`). A new importer that catches and continues must do
  both halves too: a savepoint without the cache rewind leaves the next record
  linked to an id that no longer exists.
  The generic CSV import does both too (`csv_import.row_savepoint`,
  `SAVEPOINT csv_row` under the import's `BEGIN IMMEDIATE`; `RowLocations.mark`/
  `rewind`; the route publishes a row's `RowOutcome` only after `RELEASE`).
  Pinned by `tests/test_csv_row_atomicity.py` (`4fcb6c36`, 2026-12-12).
  **Stage, do not mutate:** the CSV row once added its in-file duplicate key
  mid-body, so a failed row still "reserved" its key and the corrected row
  after it was skipped — a run-level set is cache state too.
- **Why:** `apply_plan` (`app/services/archive_apply.py`) catches per-item exceptions
  into an `errors` list and then returns normally, at which point `get_db()`
  commits (`app/database.py`). The shape reads as safe — every item is in a
  `try`, and the failure is reported — which is exactly why nobody checks it.
  An archive is untrusted input, so the failing record is not hypothetical.
  **The two halves do different jobs.** The preflight
  (`archive_plan._record_preflight`, plus the platform decision, G190) is what
  lets the **preview** name a refusal before the user applies, so plan and
  apply agree; a savepoint alone would report `create` for a record apply then
  refuses. The savepoint is what makes the **unpredicted** class harmless — a
  value SQLite will not bind, a UNIQUE collision the pairing missed — because
  every further preflight check closes one value and leaves the class open.
- **And "completely" means the record's *effective* state, not the keys the
  caller happened to send.** A partial mapping is not a row: on an insert an
  absent column takes its `SCHEMA` default, and on a partial update the row
  already holds a value the request never mentions. A guard written as
  `values.get("owned") == 1` therefore passes for
  `insert_item(db, title="X", wishlisted=True)` — whose effective `owned` is
  the default 1 — and for any update that does not resend `owned`. Resolve the
  default for inserts, and query the existing rows for updates, before the
  first write; for a bulk update preflight *every* target so a mixed selection
  refuses whole rather than half-applying. (Issue #125 plan review, codex R1,
  applied at T4 2026-09-16 `27957df`; the pin is
  `tests/test_item_write.py::TestWishlistedRefusals`.)
- **Evidence:** issue #116, commit `ab64c45`, 2026-09-08. Found in plan review
  (codex `R6`) before it shipped. The plan already stated the governing
  invariant — "an archive is untrusted input and must not be able to raise an
  `IntegrityError` out of an import" — but enumerated only two of the table's
  four constraints; `UNIQUE(item_id, copy_number)` and
  `CHECK(acquisition_price >= 0)` were unaddressed. **Then four more holes
  opened behind a preflight that was "complete" each time**, all found by
  review, none by the suite (plan `archive-record-savepoint`, 2026-12-02,
  probe `plan-archive-split-probes/test_probe_write_class.py`, one hand-made
  record each, before the savepoint):

  | record | report | left committed |
  |---|---|---|
  | `publish_year: 10**30` (bind class) | 1 error, `imported: 0` | 1 location, 1 game platform |
  | `publisher: {"x": 1}` (bind class) | 1 error | 1 location, 1 game platform |
  | `id: "abc"`, private, in Trash (C4) | 1 error, `imported: 0` | the item, **visible** and live, 1 copy, no tags; location; platform |
  | a UPC a live item of another title holds (C11) | `UNIQUE constraint failed` | 1 location, 1 game platform |
  | a non-scalar `date_started` (B3) | 1 error | the item row; a corrected re-import in `skip` mode then skipped it |

  Fixed by the savepoint (`3c32f0ea`, history rows `edcce7d8`), with C4 and
  C11 also fixed at their cause (`cafb135e`, `ceffed9c`) and copy integers
  range-checked in the preflight (`5d1001ea`).
- **Verify:** the pins assert on the *database* after the call returns, not
  on the response body — a partial write is invisible in the report by
  definition:

```bash
python -m pytest "tests/test_archive.py::TestArchiveCopiesImport::test_a_rejected_item_leaves_nothing_behind" \
  "tests/test_archive_record_savepoint.py::test_a_create_that_fails_at_the_write_leaves_nothing" \
  "tests/test_archive_record_savepoint.py::test_an_update_that_fails_at_the_write_changes_nothing" \
  "tests/test_archive_record_savepoint.py::test_b3_a_non_scalar_personal_value_leaves_nothing_and_a_corrected_retry_creates" -q
```

  Then, in `ImportRun.savepoint`, drop the `db.execute(f"ROLLBACK TO {name}")`
  line (keep `RELEASE` and the rewind), clear `__pycache__` (G97) and run
  again: the five `test_archive_record_savepoint.py` cases must fail, on their
  physical row counts; the seven `test_a_rejected_item_leaves_nothing_behind`
  cases stay green, because the preflight refuses those records before any
  write. Restore, clear `__pycache__`, and all twelve pass (measured
  2026-12-03 at `edcce7d8`: 5 failed, 7 passed; restored 12 passed). The old
  mutation — move the validation below `insert_item` — no longer reds the
  first pin: the record now raises inside its savepoint and leaves nothing,
  which is the point. That pin now guards only what the preview names.
  A fully refused archive with item work selected leaves the import's
  `BEGIN IMMEDIATE` **open** (the lock is taken before any record runs), so
  the caller commits or rolls back; the `_import` helper's tolerance of
  `no transaction is active` covers only a selection with no item work.
- **Status:** documented. Not a lint candidate — no checker can tell a
  validating `try` from a swallowing one.

## G86 — An item with no `item_copies` row is a real state, not a fixture artefact

- **Rule:** a query that answers "where is this item?" from `item_copies` must
  decide, explicitly, what an item with **zero** copy rows means — and every
  such reader must decide the *same* way, or two surfaces will contradict each
  other about the same shelf. The answer in this codebase is: fall back to the
  `items.location_id` seam, which is then the only answer there is. Guard it
  with `NOT EXISTS (SELECT 1 FROM copies_live WHERE item_id = i.id)` so an
  item that *has* copies is judged entirely on them. **Since
  `feat/soft-delete-copies-seam` that guard reads the view, so an item whose
  only copy is trashed is a zero-copy item** — it falls back to the seam,
  which is the same answer `delete_copy` already produces for a hard-deleted
  last copy.
- **Why:** a location makes a first copy only for an **owned** item.
  `sync_primary_location` has had that rule since `dbd8e69f` (2026-12-23), and
  migration 26 and `backfill_legacy_locations` had it before. So **an unowned
  item with a location has no copy row** unless a person added one or it was
  owned before. That holds for one added today as well as one from an upgrade,
  and the shelf audit has never filtered on `owned`. A plain inner join drops those rows from every audit silently. The
  same absence appears in tests, where `_insert_item` writes `items` directly
  and never reaches `sync_primary_location` — which makes it look like a test
  artefact and invites the wrong fix.
- **Evidence:** issue #116, 2026-09-08. Three tasks hit it independently:
  the shelf audit (`6b64f01`, where the plan's specified inner-join SQL broke
  `test_inventory_missing_endpoint`), Scan's Inventory mode (`7d2fb88`, where a
  zero-copy item at its own shelf reported `relocated` instead of `confirmed`),
  and the archive export (`80a232f`, where `_seed_full_library` turned out to
  be the suite's only located item without a copy row and broke the round-trip
  comparison). Only the last was really a fixture problem.
- **Verify:** the audit and the scan agree about the same shelf:

```bash
grep -n "NOT EXISTS" app/services/audits.py         # the audit's expected set
grep -n "if copies" app/routers/scan_inventory.py   # the Inventory scan's "here"
python -m pytest tests/test_scan_modes.py tests/test_audits_service.py -q
```

  Since plan `audit-sessions` (2026-10-21) the audit's query lives in
  `audits.expected_rows` (moved verbatim from the removed
  `/api/inventory/missing`), widened to one row per copy; the copy-less row has
  `copy_id` NULL.

  **A write that moves or deletes copies must decide it too.** A duplicate
  merge gives an owned, located item with no copy row its first copy before the
  copies move (`item_merge._seed_first_copy`, `9e666b1f`, 2026-12-22);
  otherwise that shelf goes with the deleted row, or an arriving copy's
  overwrites it.

- **Status:** documented. **Retire when `items.location_id` is retired** — the
  entry exists only because the seam does. Lint candidate, weakly: a query
  selecting `FROM item_copies` with no zero-row branch is mechanically
  findable, but the false-positive surface (every write path, every ordering
  query) is probably too wide to be worth it.


## G87 — "Key absent" and "key present but empty" are different answers

- **Rule:** when an import format gives a *missing* field a back-compatibility
  meaning, the validator must carry that absence through as a distinct value —
  a `None` sentinel, not the empty container. Normalising `{}` / `[]` / absent
  onto one value destroys the only evidence of which the file meant, and the
  two branches then cannot diverge no matter what the caller does.
- **Why:** in the archive import (`archive_reader._validated_copies`,
  `archive_apply._import_copies`), a missing `copies` key means "this archive predates
  copies, synthesize the legacy one-primary-from-`location`" and `copies: []`
  means "this item genuinely has none, restore exactly that". Both arrived at
  `_import_copies` as `[]`, whose `if not copies: return` left `insert_item`'s
  placeholder primary in place — so a located wishlist item exported as
  `copies: []` reimported with a copy it never had, and no round trip could be
  exact. The bug is invisible from either branch alone: the missing-key test
  and the export-empty test both passed throughout.
- **Evidence:** issue #116 diff review B3, 2026-09-08. The reviewer's probe
  round-tripped a located zero-copy item and got `[(1, 1)]` back instead of
  `[]`. The fix is `_validated_copies()` returning `None` for the absent key,
  and a `delete_copies_for_item()` arm on the funnel for the empty one.
- **Verify:** the two branches produce different rows.

```bash
python -m pytest tests/test_archive.py -q -k "no_copies_key or explicit_empty or round_trip"
```

- **Status:** documented. Not a lint candidate — "which absent values mean
  something" is a per-format judgment no scanner can make. Applies to any
  future child collection in the archive (`tags` already has the same shape,
  and is *deliberately* not distinguished; if that ever changes, this is the
  entry to read first).


## G88 — A source guard must exempt a canonical path, never a basename

- **Rule:** a repository-wide guard that scans for a forbidden construct and
  skips the one approved writer must compare the **repository-relative path**,
  not `Path.name`. And it must scan the same normalised text its sibling guards
  scan — comment-stripped and with adjacent string literals joined — or the
  construct hides by being split across two lines.
- **Why:** `path.name == "item_copies.py"` exempts *any* file of that name
  anywhere under `app/`. A future `app/routers/item_copies.py` is a completely
  different module, and it would have been free to write raw SQL to the table
  the guard exists to protect. Separately, scanning line-by-line with
  `re.search` means `"INSERT INTO " "item_copies (...)"` across two adjacent
  literals never matches, while the update guard's `_raw_update_hits` sees it —
  so two guards over the same table disagreed about what counts as a write.
- **Evidence:** issue #116 diff review M1, 2026-09-08. Both bypasses were
  demonstrated by restoring them as mutations: a raw-SQL `app/routers/
  item_copies.py` and an adjacent-literal insert both left the guards green.
  Neither was a live defect — no production file was wrong — which is exactly
  why it survived: a gate that does not gate looks identical to a gate nothing
  has tripped.
- **Verify:** the guards catch both bypass shapes.

```bash
python -m pytest tests/test_item_write.py -q -k "basename or adjacent_string"
```

- **A finer bypass than M1's: a split *inside an identifier*.** The shared
  normaliser joins physical lines with a **space**, which is right for a
  statement split across adjacent literals (`"INSERT INTO " "item_copies …"` —
  SQL tokens are space-separated anyway) and wrong for a name split mid-token:
  Python concatenates `"deleted" "_at = …"` into `deleted_at = …`, but the
  buffer holds `deleted _at = …` and a `deleted_at` needle misses it. Found on
  `feat/soft-delete-collisions` (`c5a86db`, 2026-09-21) by the bypass pin the
  plan required for the new `deleted_at` guard — which is the argument for
  writing one for every new guard. That guard's pattern tolerates whitespace
  around the underscore (`DELETED_AT_ASSIGNMENT`); a split at any other
  character is stated in its comment as undefended rather than pretended away.
- **Status:** documented. **Sibling defect still open:** the `items` guards at
  `tests/test_item_write.py:156`, `:195` and `:214` use the same basename
  exemption for `item_write.py` and have not been converted — M1 was scoped to
  `item_copies`. Fix them together with the next change that touches either.
  The **`deleted_at` guard** added by `feat/soft-delete-collisions` is
  path-exempt from the start, and carries its own basename and
  adjacent-literal bypass pins; the three old guards still do not.


## G89 — When adding a NOT NULL column to `items`

- **Rule:** adding `NOT NULL` to `items` is **not** a self-contained schema
  change — it is a change to the portable archive's compatibility surface, and
  it breaks the import of every archive file written before it. Two edits go
  with the migration, one in `app/services/archive_format.py` and one in
  `app/services/archive_plan.py`:
  1. add the column to the `_ITEM_COLUMNS` whitelist (`archive_format.py`), or
     export drops it silently and a restore resets it;
  2. **coerce it on import**, because the import builds its field dict as
     `{col: item_norm.get(col) for col in _ITEM_COLUMNS}`
     (`archive_plan._create_fields`) and `.get()`
     turns an absent key into an explicit `None`, which `insert_item` passes
     straight to SQLite as a `NOT NULL` violation.
- **Why:** `_build_items` selects `items.*`, which reads like "everything is
  carried automatically" and is why the cover-attention-queue plan asserted
  exactly that. It is not: the *serialisation* immediately below the select
  copies only `_ITEM_COLUMNS` (`archive_export._build_items`), and both import
  paths read back through the same tuple (`archive_plan._create_fields`,
  `archive_plan._update_fields`). The failure is also asymmetric and
  therefore easy to miss — the round-trip of a *freshly written* archive works
  perfectly, because it has the key. It is the archive on the user's disk, from
  before the upgrade, that dies. Nothing in the test suite exercises that
  direction unless you write it.
- **Evidence:** 2026-09-09, migration 32 (`cover_review_dismissed`,
  `62efd11`). Caught before commit by probing `insert_item` with an explicit
  `None`: `IntegrityError: NOT NULL constraint failed:
  items.cover_review_dismissed`. Both directions are now pinned in
  `tests/test_archive.py` —
  `test_round_trip_preserves_a_cover_review_dismissal` and
  `test_an_archive_predating_the_dismissal_column_still_imports`, the second
  written by stripping the key from a real archive's `library.json`. It was
  verified to fail without the coercion.
- **Verify:** every `NOT NULL` column on `items` is in the whitelist.

```bash
python -c "
import sqlite3, re
from app.services.archive import _ITEM_COLUMNS
src = open('app/services/archive_plan.py').read()
print('whitelist size:', len(_ITEM_COLUMNS))
print('coercions in import:', src.count('cover_review_dismissed'))
"
grep -n "NOT NULL" app/database.py | grep -i "ALTER TABLE items"
# every column listed there must appear in archive._ITEM_COLUMNS and be
# coerced at the insert path, archive_plan._create_fields
```

- **Exceptions:** `household_id` and `visibility` are NOT NULL and
  deliberately outside `_ITEM_COLUMNS`. An archive carries no household (it
  imports into the importer's; Households 1b, T6, `797b38d3`). `visibility`
  stays outside the tuple because `insert_item` refuses it (`_MANAGED`), and
  the create path maps the tuple onto that funnel. The archive still carries
  it, as its own key on each item (format 3, `_archive_visibility`): an
  import creates a private record private through the update funnel, and on
  the update path applies it only to tighten, never to widen. A v1/v2 archive
  has no key, so its items take `household`. An omitted column takes its
  default; only a whitelisted one can arrive as an explicit `None`.
- **Status:** documented. **Lint candidate** — this is mechanically checkable
  (read `PRAGMA table_info(items)` for `notnull=1`, assert each name is in
  `_ITEM_COLUMNS`), and a lint would not depend on anyone remembering to read
  this entry.

## G90 — `x-show` does not remove a form control from submission

- **Rule:** hiding a control with `x-show` still submits it. `x-show` sets
  `display: none` and nothing else, and a hidden `<select>`/`<input>` that has
  a name and a value is still a **successful control**, so the browser posts
  it. When the point of hiding a field is that it no longer *applies*, add
  **`:disabled`** — that is what removes it from the submission. Keep the
  `x-show` for the visual result; the two bindings do different jobs.
- **Why:** it lands as wrong data, not as a visible bug, and the server cannot
  tell. The field arrives looking exactly like a deliberate choice, so any
  validation that only asks "is this a legal value?" passes it. Nothing in the
  unit suite sees it either: the route is called directly, so the *browser's*
  decision about what to submit is never exercised.
- **Evidence:** issue #120's manual entry panel (2026-09-09, `4bcfa4d`), found
  by the codex prep review before any code existed. The panel's platform
  `<select>` is `x-show="mediaType === 'video_game'"`. `manual_add` reads
  `platform` unconditionally (`app/routers/items.py`) and
  `app/services/item_write.py` validates only that the value is a key in
  `get_game_platforms` — never that the media type is `video_game`. So
  choosing PlayStation 5, switching the type to DVD and submitting stored
  `ps5` on the DVD row. Shipped with `:disabled="mediaType !== 'video_game'"`
  and an E2E pin that asserts the control is disabled, not merely hidden.
- **Sibling:** **G59** is the same rule for a *URL-building* binding — an
  `x-show`n element whose `:src` still evaluates and still fetches. Same root
  (`x-show` guards visibility and nothing else); different casualty, so both
  entries stay.
- **Verify:** every named control whose `x-show` gates whether the field
  applies also carries `:disabled` — a hit here without one is the trap:

```bash
grep -rn 'x-show="[^"]*"' app/templates/ | grep -E 'name="[a-z_]+"' | grep -v ':disabled'
```

- **Two ways to miss it, both from one plan.** `plan-feature-profiles-sweep`
  (2026-09-28) cleared Scan's Lend-only `borrower_id` select because
  "`scan.js` sends `borrower_id` only in `lend` mode". That read the
  `formData.set(...)` line and missed the `new FormData(form)` above it, which
  collects every successful control first; the Codex diff review caught the
  stale POST. The grep above missed it too: the `x-show` sits on a wrapper
  `<div>` and the named `<select>` is a child, on another line. Check the
  submission path the code actually builds, and read the wrapper as well as
  the control. Fixed with `:disabled="mode !== 'lend'"` and an E2E pin that
  reads the Add-mode POST body (`tests/e2e/test_scan.py`).
- **Status:** documented — a lint candidate, and the grep above is most of
  one. What stops it graduating is that "hidden because it does not apply" and
  "hidden but still meant" are indistinguishable from the markup.

## G91 — When a shared Alpine component gains a page-level listener or a dataset read

- **Rule:** first ask **how many roots of it exist on one page**. A component
  mounted by a swapped-in fragment can have many live instances at once, so
  anything new that reaches *outside* its own root — a `window`/`document`
  listener, a read of a `data-*` attribute only one host sets — must be gated
  on a host marker the root carries (`rootEl.dataset.<host> === '<value>'`),
  and any such parse must tolerate the attribute being absent.
- **Why:** both failures land in the *other* hosts, which the change was not
  about. An ungated `window` listener registered per instance means one event
  mutates every instance. An ungated `JSON.parse(rootEl.dataset.x)` throws
  inside `init()` on every host that does not carry the attribute — and under
  Alpine that kills the rest of that component's initialisation silently, so
  an unrelated feature on those hosts simply stops working.
- **And a direct `el.value =` desynchronises from `x-model`.** Once one host
  binds a field with `x-model`, any code that still assigns the DOM value
  leaves the component's own state stale, so everything derived from it — a
  label, an `x-show`, a `:disabled` — disagrees with what is submitted. Route
  every programmatic change through the state, not the element.
- **Evidence:** issue #120 (2026-09-09, `4bcfa4d`), all three found by the
  codex prep review. `manualAddForm` is mounted by the new `/scan` panel *and*
  by every `not_found` scan card — and its own comment already said several
  cards can coexist. Shipped with `data-manual-host="panel"` gating the
  listener and the label map, `JSON.parse(… || '{}')`, and `applyTemplate`
  routing the media type through `this.mediaType`.
- **Verify:** every `window`/`document` listener registered inside an
  `Alpine.data` factory is either on a single-root component or host-gated:

```bash
grep -n "addEventListener" static/js/components*.js
```

- **Status:** documented.

## G92 — A Jinja global makes the template unrenderable outside the app

- **Rule:** registering a helper or constant on `templates.env.globals` in
  `app/main.py` is invisible to any **hand-built** `Environment`. Several E2E
  tests render one fragment in isolation that way, and a template that reads a
  new global raises `UndefinedError` **there only**. Build such an environment
  with `tests/e2e/conftest.py`'s `template_env()`, which copies the globals and
  filters off the app's own env rather than re-listing them.
- **Why:** the unit suite goes through the app, so it cannot see this at all —
  the failure appears only in the E2E suite, at a phase boundary, in tests the
  change had nothing to do with. The error names the *template* line, which
  points at the feature rather than at the environment that is missing.
- **Evidence:** issue #120's `creator_label` global (2026-09-09) reddened three
  tests in `tests/e2e/test_scan.py` that render `fragments/scan_result.html`
  through a bare `Environment`. **It was the second instance:** a comment
  beside `search_langs` in the same helper already described the identical
  failure from a previous occurrence, having been fixed by passing that one
  through the context. Fixed for the class in `d1a78b5` by deriving the
  environment from the app's instead.
- **Verify:** no test builds a bare environment for an app template:

```bash
grep -rn "Environment(loader=FileSystemLoader" tests/
# every hit should be template_env(), or a template that reads no global
```

- **Status:** documented — a lint candidate: "`Environment(loader=...)` in
  `tests/` that is not `template_env()`" is mechanically checkable.

## G93 — Defining a helper in a large test module can silently shadow one

- **Rule:** **grep the module for the name first.** Python keeps the last
  definition, so a second `def _login_page(...)` with a different signature
  rebinds the first — and every earlier caller now calls yours. No error is
  raised at import; the failure surfaces as a `TypeError`/`AttributeError`
  inside tests your change never touched.
- **Why:** the traceback points at the *victims*, not at the new code, and
  running the new test alone passes — it is the only caller using the new
  signature. Only the full file, or the full suite, shows it.
- **Evidence:** issue #120 T8 (2026-09-09). A new helper named `_login_page`
  was added at the end of `tests/e2e/test_scan.py`, which already had one at
  `:267` taking a caller-built context. Three camera tests failed with
  `AttributeError: 'dict' object has no attribute 'new_context'`. The new test
  passed in isolation throughout. Resolved by reusing the existing helper.
- **Verify:** duplicate top-level defs in the E2E modules —

```bash
for f in tests/e2e/*.py tests/*.py; do
  grep -oE '^def [a-zA-Z_]+' "$f" | sort | uniq -d | sed "s|^|$f: |"
done
```

- **Status:** documented — a lint candidate; the loop above is already the
  check, and it has no false-positive surface worth speaking of. **`make
  check-ruff` does not cover it:** ruff's `F811` fires only when the first
  definition is unused, and here earlier tests call it. Probed 2026-11-13
  (`ruff-lint-gate`) against a two-`_login_page` module: clean.

## G95 — When excluding tests from a gate target, exclude by path, not by marker

- **Rule:** A command that **counts** tests (`pytest --co -q`) may only ever be
  narrowed with `--ignore=<dir>`. A `-m "not <marker>"` deselection is legal on
  a command that **runs** tests and illegal on one that counts them. So a test
  that must stay off the gate gets its own directory, and every counting
  command ignores that directory by path — the marker is a second fence, never
  the only one.
- **Why:** the two commands report in different formats and only one of them
  parses. `scripts/stamp_test_badges.py` reads the count out of the collection
  summary with a regex anchored on `^(\d+) tests? collected` (`make verify` did
  too, until its own count was removed on 2026-12-24). With nothing deselected pytest prints
  `239 tests collected`, which matches. Deselect a single test and it prints
  `238/239 tests collected (1 deselected)` — which does **not** match, so the
  badge stamper raises. The failure names the count, not the flag that broke it, so
  it reads as a collection problem rather than as the `-m` someone just added
  one line away. A *run* is unaffected: `N passed, 1 deselected` is a format
  nothing here parses.
- **Evidence:** measured on pytest 9.0.3 while planning issue #123
  (2026-09-10), before the code existed — which is why `tests/contract/` is a
  directory rather than a bare `live` marker. `766d57c` added
  `--ignore=tests/contract` to `test`, `test-verbose`, `test-fast`, the count
  `verify` had then and `stamp_test_badges.py`'s unit suite, and `-m "not live"` only to
  `test` and `test-e2e`, the two that run. Both fences are deliberate: the path
  ignore is what keeps the counts parseable, the marker is what catches a
  `live` test landing in the wrong directory later.
- **Verify:** the asymmetry, in two lines —

```bash
# Both include tests/contract/, so the marker actually deselects something.
python -m pytest tests/ --ignore=tests/e2e --co -q | tail -1
# -> 3059 tests collected                       <- parses
python -m pytest tests/ --ignore=tests/e2e -m "not live" --co -q | tail -1
# -> 3058/3059 tests collected (1 deselected)   <- does not match
grep -n 'tests\? collected' Makefile scripts/stamp_test_badges.py
```

  The first prints a bare count; the second prints the `N/M … (k deselected)`
  form. Every command the third line finds must be of the first shape. **The
  `-m` has to deselect a real test for the difference to appear** — run this
  against a path that contains one, or both lines print the bare form and the
  check silently proves nothing.
- **Status:** documented. Lint candidate — "a `--co` invocation in `Makefile`
  or `scripts/` that also carries `-m`" is a one-line grep and would belong in
  `scripts/check_test_conventions.py`.

## G96 — When a write funnel's own helper writes back through the other funnel


- **Rule:** `item_write.update_item_fields(db, item_id, {"location_id": …})`
  re-enters `item_copies.sync_primary_location`, which **creates** a primary
  copy of an **owned** item when it finds none (an unowned item gets none, so a
  test of this order needs an owned one). So any code that removes or demotes
  copies and then writes the `items.location_id` seam must leave the item with
  its intended primary **before** the seam write — or the seam write puts back
  the row that was just removed. Order the promotion first, then the seam. The
  same applies to any future path that clears copies and re-points the seam in
  one transaction.
- **Why:** the two funnels call each other by design — the seam mirrors the
  primary, and `update_item_fields` exists partly to keep that true — so the
  re-entry is invisible at the call site. It reads as one ordinary funnel call.
  And the failure is not an error: `delete_copy` returns a sensible dict, the
  route answers 200, the fragment re-renders, and the only symptom is a copy
  the user deleted quietly reappearing with a fresh id, its condition, price
  and provenance gone. A "removing the last copy leaves no copies" assertion
  catches it; a "the seam is NULL" assertion alone does not, because the
  invented copy is created *at* the location the seam still held.
- **Evidence:** plan `item-copies-surface` T2, 2026-09-11 (`e5092af`). Found by
  the G31 mutation pass rather than by a failure — mutation M7 reordered the
  promotion after the seam write and turned
  `test_removing_the_primary_promotes_the_lowest_numbered_survivor` and
  `test_the_promoted_survivor_keeps_its_shelf_position` red; a second mutation
  (M9) made the last-copy branch re-send the item's own location instead of
  NULL and resurrected the deleted copy exactly as described. Neither was ever
  a live defect — the ordering was right from the first draft — which is
  precisely why it is worth writing down: nothing in the code's shape would
  have told the next reader that the two lines cannot be swapped.
  Related: **G18** (the read and the writes are one transaction under
  `BEGIN IMMEDIATE`) and **G86** (a located item with no copies is a real
  state, so "no copies left" is never a reason to invent one).
- **Verify:** the promotion is ordered before the seam, and the pins that
  prove it are still present:

```bash
grep -n "Promote \*before\* touching the seam" app/services/item_copies.py
python -m pytest tests/test_item_copies.py -q -k "promotes_the_lowest or invent_a_replacement"
```

- **Status:** documented. Not a lint candidate — "these two statements are
  order-dependent" is not mechanically findable; the defence is the mutation
  pass, which is G31's job.


## G97 — A G31 mutate-and-restore inside one second can leave stale bytecode

- **Rule:** clear `__pycache__` after **both** halves of a mutation pass —
  after applying the mutation and after restoring — before re-running the
  tests. `find . -name __pycache__ -type d -prune -exec rm -rf {} +`. Do not
  trust a checksum or `git diff` as proof the restore took effect: they check
  the *source*, and the interpreter may not be reading it.
- **Why:** CPython invalidates a `.pyc` on the source's mtime **at one-second
  granularity** plus its size. A G31 pass edits a file, runs pytest (writing a
  `.pyc`), restores the file and runs pytest again — often well inside one
  second. If the mutation is size-neutral, the restored source has the same
  size and the same whole-second mtime as the mutated one, so the stale
  bytecode is reused and the second run silently executes the mutation. The
  failure is maximally confusing: the source on disk is provably correct,
  `git diff` is empty, the checksum matches, and the tests fail anyway — which
  reads as a real bug in code you just restored. It can also fail the other
  way, leaving a mutation green and a pin looking dead.
- **Evidence:** issue #125 T4, 2026-09-16 (`27957df`). The mutation moved one
  call from before a write to after it — exactly size-neutral. Restoring it
  left `item_write.cpython-314.pyc` written at `00:56:11.532` against a source
  restored at `00:56:11.956`; five refusal pins stayed red across three
  separate runs while `sha256sum` matched the known-good copy. ~20 minutes
  lost before the timestamps were compared. Reproduced deliberately afterwards.
- **Verify:** the two mtimes land in the same second and the sizes match, yet
  behaviour differs —

```bash
stat -c '%s %y' app/services/item_write.py app/services/__pycache__/item_write.cpython-*.pyc
```

- **Status:** documented. **Lint candidate:** a `make` target or a conftest
  hook could clear `__pycache__` unconditionally before a mutation run, or
  `PYTHONDONTWRITEBYTECODE=1` could be set for the test targets — either would
  remove the trap mechanically rather than by remembering.


## G98 — A legacy-migration test built from current bootstrap SQL proves nothing

- **Rule:** build a legacy-database fixture from the bootstrap schema **as it
  was before** the migration under test — `SCHEMA` plus the numbered entries up
  to that point, plus the auxiliary CREATEs *minus* the new ones. Never run the
  current `MIGRATION_TABLES` before `_run_migrations`, and assert through
  `sqlite_master` that the new table is **absent** before migrating. Then
  mutation-test each numbered CREATE independently, not just the seed.
- **Why:** `_run_migrations` runs the numbered loop *before*
  `executescript(MIGRATION_TABLES)`, and `_is_benign_migration_error`
  (`app/database.py`) answers *benign* for `no such table` whenever the table
  is named in current `MIGRATION_TABLES`. So a missing or broken numbered
  CREATE records its seed version as applied and leaves a permanently empty
  table on a real user's upgrade — while a fixture that ran current
  `MIGRATION_TABLES` first has already created the table and stays green. The
  test reads as coverage of the upgrade path and covers nothing. This is the
  one path in this repo that is **irreversible against a real collection**.
  `tests/test_items.py::TestMigrationLoggingDefersOutsideTransaction::_legacy_db`
  already states the rule for a different reason (later schema baked into a
  CREATE); this is the table-level face of it.
- **Evidence:** issue #125 plan review (codex R3), applied at T1, 2026-09-16
  (`913513b`). The plan's original fixture recipe was `SCHEMA` + entries 1–32 +
  `MIGRATION_TABLES`, while the same task added the new CREATEs to
  `MIGRATION_TABLES` — so entries 33 and 34 were `IF NOT EXISTS` no-ops and the
  test passed with entry 33 deleted. The rebuilt pre-33 fixture reds on all
  three mutations, each on table or seed state rather than a version row.
- **Verify:** remove each new numbered CREATE in turn; the legacy test must
  fail on a missing table or missing seed rows, never merely on
  `schema_version` —

```bash
python -m pytest tests/test_lists_migration.py -q -k "predates or create_and_seed"
```

- **A new table with no seed rows: only *deleting* the numbered entry reds.**
  Replacing a numbered CREATE's SQL with `SELECT 1` leaves the upgrade test
  green, because `executescript(MIGRATION_TABLES)` then creates the table from
  its copy and there is no seed for the fixture to miss. The mutation that
  catches anything is removing the entry (the `schema_version` row is gone);
  the numbered body is checked only by `test_schema_parity` against its copy.
  Plan the mutation instruction accordingly — "break 45's SQL, confirm red"
  is unsatisfiable for a seedless table. Measured `d1d691d` (2026-10-20, plan
  `audit-sessions` T1). **To make the numbered body itself red on a missing
  table**, patch `database.MIGRATION_TABLES` *and* `_MIGRATION_TABLE_NAMES` to
  the pre-`n` bootstrap during the upgrade only (the pattern in
  `tests/test_personal_state_migration.py` and
  `tests/test_user_identities_migration.py`). Build the fixture with
  `conftest.replay_entry`, never `conn.execute(sql)` over the entries: a
  Python step (99, 100) is a callable and raises `TypeError`. Measured
  `9011504d` (2026-12-02, plan `external-identities` T1, codex R1).
- **Key rebuilds too (Households 1b, `f065955e`, 2026-11-30):**
  `bootstrap_sql_before(n)` also reverses every Python migration step above
  `n` that edited a `MIGRATION_TABLES` copy. A step carries its edit as
  attributes (`copy_edit = (old, new)`, or `.table` naming a `KEY_SPECS` entry
  with `copy_old`/`copy_new`), and the pre-pass asserts the new text is present
  before swapping it back. A new rebuild step that edits a copy without those
  attributes leaves every pre-`n` fixture built with the new key.
- **Status:** documented. Not a lint candidate — whether a fixture is "pre-N"
  is a judgment about intent, not a grep.


## G99 — A docs task cannot know the version; never write one into a doc

- **Rule:** a plan's docs task writes the *content* of an upgrade note but not
  its version number. Leave the heading's version as `X.Y.Z` (or omit the
  heading and let `/release` add it), and let the release fill it in. Anywhere
  a doc must name the version it ships in, that text is the release's to write.
- **Why:** the docs task runs inside `/run-plan`, and `/release` step 2 chooses
  the version *later* — so any number the docs task writes is a guess about a
  decision that has not been made. Issue #125's docs task wrote
  `### After upgrading to 0.42.0` because the design plan's `## Sequencing`
  said the recommendation was one minor release carrying both halves. The
  second half slipped, the same section's fallback ("ship this as a patch")
  applied instead, and the release went out as **0.41.1** — leaving a public
  upgrade note pointing at a version that does not exist. Caught at step 4b of
  the release that shipped it, which is the last place it could have been
  caught: after the tag it is a published doc.
- **How it shows up:** `grep -rn '<next-version>' docs/` at release time finds
  a heading naming a version the changelog has never heard of. The docs read
  fine in isolation — nothing in the plan set is wrong — which is why only the
  release notices.
- **The other direction: a release that does not stamp it.** 0.75.0 shipped
  its buy-links upgrade note under a heading still reading `X.Y.Z`, so the
  next plan's docs task (`audible-import` T11, 2026-11-09) found an unstamped
  heading holding last release's note and had to stamp it `0.75.0` before
  adding its own. `/release` step 4b must replace `X.Y.Z` with the version it
  is cutting, and a docs task that finds an `X.Y.Z` heading should check the
  changelog before adding to it.
- **Status:** documented. A lint is possible but weak — it would have to know
  the unreleased version to know which mentions are stale. The cheap guard is
  step 4b's existing sweep: grep the docs for any version string newer than the
  changelog's top released section.


## G100 — When an add path has a duplicate guard before the provider call *and* one at the insert

- **Rule:** apply any existing-row transition (promotion, merge, status
  change) at **every** guard that can return that row — and start with the
  earliest. The pre-provider identity guard is the normal existing-row path;
  a guard beside the insert usually sees only a row that a rival inserted
  while the provider call was in flight.
- **Why:** the guard beside the insert looks like the place to edit — it is
  already under the write lock and already answers the duplicate card — so a
  change made only there reads as complete and passes a race-shaped test. But
  a row that existed before the request never reaches it. Issue #125's plan
  put the Add-mode promotion only at `_scan_upc`'s two media-keyed save
  guards; the barcode-only guard above the UPC lookup returns `duplicate`
  first, so an already-wishlisted DVD or game would never have been promoted.
  Caught by the plan review (codex-R2), fixed in `7150cc5` (2026-09-16).
- **Verify:** the tests seed the row *before* the request and forbid the
  provider call, so they only pass if the early guard does the transition:

```bash
python -m pytest tests/test_scan_upc_enrichment.py -k "PromotesTheWishlist" -q
```

  When adding a guard-side behaviour elsewhere, read the route from input
  normalisation through every `duplicate` return, and test a pre-seeded row
  with the providers mocked to fail if called.
- **The earliest guard can read a child table with no items join — and then it
  bounces.** Music (`music_releases`) and periodicals (`periodical_issues`)
  each check for a duplicate in their own table and redirect to the item,
  before the insert funnel is ever reached. With a trashed item that redirect
  lands on a page reading `items_live`, which bounces to Browse: the user
  re-adds something and is sent somewhere unrelated. So the restore goes at
  that guard. For periodicals it is the **only** restore — the insert carries
  no ISBN or UPC, so the funnel cannot see the collision at all. Two instances
  found on `feat/soft-delete-collisions` (`5cb6d7a`, 2026-09-21); any new
  media type with its own record table repeats the shape.
- **An ownership transition cannot be applied to intent a caller never states.**
  Four add paths inserted owned and then demoted to the wishlist in a *second*
  transaction. Against a funnel that restores, that is wrong twice — a
  wishlist-mode re-add of a trashed owned row restores it and then demotes
  something the user owns. The intent has to ride the insert
  (`_save_item(..., owned=False)`, `fd856e4`); a two-step writer added later
  reintroduces the bug with nothing to flag it.
- **A broad catch in front of a fallback insert hides the guard that is
  missing.** `/api/store/queue` had no guard beside the insert at all. A
  rival row saved during the metadata lookup made `_save_item` raise
  `IntegrityError`; the route's `except Exception` logged it as a failed
  lookup and fell through to the bare-add fallback, which claimed the same
  `UNIQUE(isbn, media_type)` slot and raised again — a 500 from the line that
  exists so a scan is never lost. Catch `sqlite3.IntegrityError` **before**
  the broad handler, and on every insert the fallback makes, and answer
  through the early guard's own locked block (`_existing_row_result`) so the
  promotion above applies there too. `148a2c2` (2026-11-10, plan
  `store-flush-verdict` T2); `TestStoreQueueLostRace` makes the rival insert
  from inside the lookup stub.
- **Status:** documented. Not a lint candidate — which guards are related is
  route-specific.

## G101 — When a CSV export must round-trip two independent state flags

- **Rule:** export both flags, parse both on import with "absent" as its own
  value (G87), and state the rule for files written before the second column
  existed. A column that is written but not read on import — or read and then
  overridden by a hard-coded default — does not make a round trip.
- **Why:** once two booleans allow three states, one of them cannot rebuild
  the other. Shelf 0.41.1 exported `wishlisted` but no `owned`, and the
  generic importer hard-coded `owned = True`; a wishlisted row re-imported
  as owned and a neither row as owned too. The fix needed three parts: an
  `owned` export column, a legacy rule (no `owned` column + `wishlisted=1`
  means not owned), and update mode applying each flag only when its column
  is present, so a metadata-only CSV cannot reset state (`f25b42b`,
  2026-09-16; plan review codex-R1).
- **Verify:**

```bash
python -m pytest tests/test_csv_roundtrip.py -k OwnershipStates -q
python -m pytest tests/test_reading_imports.py -k "legacy_export or without_state_columns" -q
```

- **Status:** documented. A contract test, not a lint.


## G102 — When a pin asserts a redirect with `startswith`

- **Rule:** assert a redirect target by **equality**, or on a marker only the
  success path can produce. `assert resp.headers["location"].startswith(...)`
  is a hole wherever the refusal URL extends the success URL — which is this
  app's standard shape, because `_refused()` builds
  `/item/<id>/edit?error=<code>` and the success redirect is `/item/<id>`.
  The prefix matches both, so the assertion cannot tell a save from a refusal.
- **Why:** it is the G31 failure mode with no tell. The pin passes against the
  broken code *and* the fixed code, and unlike a subset-POST (G36) there is
  nothing odd-looking to notice on review — `startswith` reads as deliberate
  tolerance for the optional `?from=` suffix, which is exactly why it gets
  written. The pin survives its own mutation check, so the G31 pass reports
  green and the reviewer concludes the pin is sound.
- **Evidence:** 2026-09-17, plan `issue-87-legacy-isbn-edit` T1 (`73dcf14`).
  `test_legacy_junk_isbn_must_be_cleared_before_the_form_saves` was repurposed
  to pin the new exemption, and its first half asserted
  `location.startswith(f"/item/{item_id}")` plus the stored columns unchanged.
  Under #87's bug the route redirects to `/item/<id>/edit?error=invalid_isbn`
  and stores nothing — satisfying **both** assertions. The pin stayed green
  through the whole G31 mutation pass and was caught only because the
  orchestrator re-ran the mutation independently and read the *pass* list
  rather than the fail list. Two sibling pins had the same shape; all three
  were tightened to `location == f"/item/{item_id}"` and then went red.
- **The general form:** an assertion is only a pin if the failure it is
  supposed to catch can violate it. When the failure path is a *longer* string
  with the same prefix, a prefix match is not an assertion.
- **What to do about `?from=`:** that is what tempts the prefix match. Post the
  form without a `from` value and assert equality, or assert
  `location.split("?")[0] == f"/item/{item_id}"` — both exclude the `/edit`
  refusal URL, which a bare `startswith` does not.
- **Verify:** every surviving prefix assertion on a redirect must be backed by
  a following read of the stored row —

```bash
grep -rn 'headers\["location"\]\.startswith' tests/
# 5 hits as of 2026-09-17, all in tests/test_items.py::TestEditFormValueFunnel;
# each is followed by a self._row(...) assertion that the refusal path fails.
# A new hit with no such follow-up is the bug this entry describes.
```

- **Status:** documented. **Lint candidate**, and a cheap one: a `startswith`
  on `headers["location"]` is mechanically greppable, and the rule "equality or
  a stored-row assertion in the same test" is checkable without understanding
  the route.


## G103 — When a wrapper route post-processes a fragment another route rendered

- **Rule:** if the fragment carries a form that **continues** the interaction,
  that form's action must come from the context, not from the inner route's
  literal path. The wrapper renders the fragment with its own action
  (`scan_action` in `fragments/scan_result.html`); the inner route passes
  nothing and the template's `|default('/api/scan', true)` keeps every other
  caller unchanged. A form that does something *else* — manual add, edit — is
  not a continuation and must not read it.
- **Why:** the wrapper's whole reason to exist is the work it does *after* the
  shared handler returns, and a hard-coded action routes the second request
  around it. Shelf Fill calls `items.scan_isbn` as a plain function and then
  assigns `position_order` and refreshes its OOB summary — but only on its own
  `added`/`duplicate` response. An unresolved card whose form posted to
  `/api/scan` would therefore create the item outside the fill session: the
  book lands with **no shelf position**, under a heading that says it was
  filed. Nothing errors, and the first request looks perfect, which is why a
  pin on the first request alone (the plan's original pin **G**) does not see
  it. The state is also persisted, so the user meets it later, on Arrange.
- **Evidence:** issue #90, 2026-09-17 (`8a1eedf`). Found in plan review by
  Codex (`plan-issue-90-bare-legacy-upc-review-codex.md`, R1) **before** the
  code existed — the design named only `POST /api/scan` and never asked which
  other routes render its fragments. The same bypass already existed on the
  sibling `legacy_ambiguous` path and had shipped unnoticed. Three routes
  render `scan_result.html` today: `items.scan_isbn`, `shelf_fill` (both
  `_render_error` and the pass-through), and `periodicals`.
- **The pin shape that catches it:** start at the **wrapper's** endpoint, scrape
  the rendered `hx-post` and assert it, then follow it through every
  unresolved hop and assert the wrapper's own post-processing ran — the primary
  copy has the *next* `position_order` against a location seeded with an
  existing placed copy, and the OOB summary is in the response. A pin that
  stops at "the card rendered" passes against the bug.
  (`tests/test_shelf_fill_036.py::TestBareLegacyUpcInsideShelfFill`.)
- **The same question, asked of JavaScript.** A form action is not the only
  thing a shared fragment can bind to one host. A `data-*` button is inert
  wherever its listener is not loaded, and it *looks* live: `scan_result.html`
  gained a `data-manual-add` button whose only listener is inside
  `scanPage.init()` (`scan.js:122`), and `shelf_fill.html` loads
  `shelf-fill.js` instead — so on `/shelf-fill` the button rendered, clicked,
  and did nothing. No status test or continuation test sees it, because a dead
  control is neither. So for **every control** a shared fragment adds, ask
  which hosts load the thing that handles it, and then either render it only
  on those hosts (the cheap answer, and the one that keeps a Shelf Fill user
  on their shelf), use a plain link or form, or move the handler somewhere
  every host loads. A source grep proving the listener exists does **not**
  prove the host loads it.
- **One instance of this is still live, deliberately.** `scan_result.html`'s
  *other* `data-manual-add` button (the error arm) is gated on `offer_manual`,
  which exactly one branch sets — `items.py:467`, the "Invalid ISBN" arm that a
  typed *title* reaches (#120). Shelf Fill passes that response straight
  through, so typing a non-barcode string into its scan box renders a dead
  button on `/shelf-fill` today. Confirmed by probe 2026-09-17
  (`HAS_DEAD_BUTTON True`). Left alone on the #90 branch because the fix is a
  judgement about #120's typed-title flow, not about legacy barcodes — but it
  is the same defect, so do not read this entry as closed.
- **Verify:** no continuation form in a shared fragment hard-codes an action,
  and no control it renders depends on a script only one host loads —

```bash
grep -n 'hx-post="/api/' app/templates/fragments/scan_result.html
# expect no hits: every form that continues a scan reads scan_action.

grep -n 'data-manual-add' app/templates/fragments/scan_result.html static/js/*.js
# every render site is gated on a host that loads the file holding the listener.
```

- **Status:** documented. **Lint candidate:** a literal `hx-post="/api/..."`
  inside a fragment more than one router renders is mechanically greppable;
  what a checker cannot decide is whether a given form is a *continuation* or
  a side-trip, which is the whole judgment. **Revisit trigger:** a fourth
  route starts rendering `scan_result.html`, or a second shared fragment grows
  a continuation form.


## G104 — `pattern` does not reject an empty input

- **Rule:** an `<input pattern="...">` that the interaction actually needs also
  needs **`required`**. `pattern` constrains a value that is *present*; against
  an empty field it does not apply, so the form submits. If the server must
  additionally tell "first render" from "submitted empty", carry an explicit
  attempt marker rather than inferring it from the field being falsy.
- **Why:** the failure is a click that does nothing and says nothing. The
  request succeeds, the same fragment swaps back in, and the user cannot tell
  whether the app is broken or they are. It also defeats a server-side
  "explain the refusal" flag written as `bool(field)`: an empty retry is
  indistinguishable from the initial render, so the explanation the code
  promises never appears — which is precisely the arm's reason to exist.
- **Evidence:** issue #90, 2026-09-17. `fragments/scan_result.html`'s
  five-digit `legacy_supplement` field shipped with `pattern="[0-9]{5}"` and
  `maxlength="5"` but no `required`; clicking **Look it up** on an untouched
  field posted, and `supplement_rejected = bool(legacy_supplement)` scored it
  as untouched, so the "Enter exactly five digits" line stayed hidden. Found by
  the Codex diff review (B2) with a real-browser probe, **after** a route-level
  suite that posts the form directly had gone green — those tests build their
  own payload and never exercise browser validation at all. Fixed in `cb8a310`.
- **The testing half, which is the durable part:** a route-level pin cannot see
  this. Any pin for native form validation has to drive a real browser and
  assert *no request was made* — count requests around the click rather than
  waiting for one (G83's "the click makes no request" row).
- **Verify:** every exact-shape field whose value the handler requires also
  carries `required` —

```bash
# Line-based grep is wrong here — the attributes routinely span lines, so
# `grep pattern= | grep -v required` reports a field that carries both.
python - <<'EOF'
import pathlib, re
for f in sorted(pathlib.Path("app/templates").rglob("*.html")):
    for m in re.finditer(r'<input\b[^>]*pattern="[^"]*"[^>]*>', f.read_text(), re.S):
        if "required" not in m.group(0):
            print(f, "—", " ".join(m.group(0).split())[:90])
EOF
# each hit is a field the form may legally submit empty. That is a decision,
# not a default — confirm it is the one intended.
```

- **Status:** documented. **Lint candidate**, and a narrow one worth building:
  `pattern` without `required` on an input whose name is a non-defaulted server
  parameter is mechanically checkable. What a checker cannot decide is whether
  the field is genuinely optional.


## G105 — When writing a query that reads `items` or `item_copies`

- **Widened by Households 1a (2026-11-30):** the same lint now maps *every*
  tenant table to a household-scoped `*_live` view and adds two write rules
  (an `INSERT` into a household table names `household_id`; an `UPDATE` or
  `DELETE` on one carries the household predicate). Every allowlist entry
  names its household class. Read the counts from the script, never from here.

- **Rule:** read through the relation's view, never the physical table. Both
  views are created per connection in `get_db()`:
  - `items_live` — `items` where `deleted_at IS NULL`.
  - `copies_live` — `item_copies` **joined to `items`**, where *both*
    `deleted_at` columns and the copy's `left_on` are NULL. A copy is live only
    if it and its item are untrashed and it has not left the household
    (`item_copies.depart_copy`, 2026-12-21), so trashing an item needs no write to its copies at all, and the
    readers that never join the items relation stop counting them with no
    per-site predicate.

  Writes stay on the physical tables — a `DELETE FROM items` matches the same
  text pattern and is not a violation — and so do the allowlisted lookups in
  `scripts/check_items_live.py`, each with its reason at the entry: **13 items
  entries excusing 15 reads across 4 files, and 8 copies entries excusing 8
  reads across 5 files** (counts read from the script, 2026-09-18). The copies
  exemptions are all one class; see **G107**.
- **The half a rewrite gets wrong: four files reach the table through a `JOIN`
  and contain no `FROM items` at all** — `app/routers/checkouts.py`,
  `app/routers/periodicals.py`, `app/services/location_order.py`,
  `app/services/romm_records.py`. A grep, a lint or a refactor keyed on `FROM
  items` alone passes all four while they read deleted rows forever. G29's
  lesson applied: filter at the shared choke point, not at each producer —
  one view, not 172 hand-written predicates.
- **And for anyone extending the lint:** it strips a string literal's **prefix
  together with its opening quote**, because `f"FROM items i "` otherwise
  normalises to `fFROM items` and slips past `\bFROM` — `f` and `F` are both
  word characters with no boundary between them. Three statements had that
  shape at census (`app/routers/items.py:901`, `app/routers/pages.py:70`,
  `app/routers/series.py:83`), and `tests/test_items_live_lint.py` pins it.
- **Why:** the failure is silent in the direction that looks benign — a deleted
  book keeps appearing in a count, and nothing errors. This file and the
  `docs/` pages may quote the construct freely: the lint scans `app/**/*.py`
  only, so nobody needs to "fix" the prose here.
- **Evidence:** `feat/soft-delete-seam`, 2026-09-18 — `06defa3` added the lint
  at a census of 172, `b8b09cc`/`87baf4a`/`7973fff` drove it to zero, `8634c46`
  gated it. Proven by mutation at census zero: `FROM items_live` → `FROM items`
  at `app/routers/tags.py:60` and `JOIN items_live` → `JOIN items` at
  `app/routers/checkouts.py:41` each red both the lint and
  `tests/test_items_live_lint.py::test_every_read_goes_through_items_live`,
  naming the line. The `checkouts.py` half is the one that matters: that file
  greps zero for `FROM items`.

  `feat/soft-delete-copies-seam`, 2026-09-18, did the same for `item_copies` —
  `a95cec0` added the view, `d8c7102` taught the lint the second relation as a
  *second block in the same script* (one normaliser, one `_spanning` — two
  allowlist formats for one invariant was the rejected design),
  `d80a143`/`94a96cc`/`2acef76` drove the census 23 → 18 → 6 → 0, `a225397`
  gated it. Same mutation proof at census zero, and the JOIN half matters again:
  `LEFT JOIN copies_live` → `LEFT JOIN item_copies` at `app/routers/items.py:1510`
  reds the lint on a statement whose only physical-table keyword is `JOIN`.
  The whole repoint passed the existing suite **unchanged**, which is what made
  it safe and also why it proved nothing about the exemptions — `9a85469` added
  `tests/test_copies_live_contract.py` for that.
- **Verify:** `make check-deleted`
- **A new statement can ride along inside an OLD entry's text — and the fix is
  never to bump the count.** On `feat/soft-delete-collisions` (`98d071d`,
  2026-09-21) the update funnel's two new lookups were textual *supersets* of
  the insert funnel's (`… deleted_at IS NOT NULL` + `AND id != ?`), so the two
  existing entries silently began spanning 2 reads each and the lint reported
  it. Raising their counts to 2 would have been exactly the over-permissiveness
  the count exists to stop. Make the statements textually distinct instead —
  the insert lookups gained `LIMIT 1`, with a comment saying the clause is
  load-bearing for the lint, not only for SQLite. And take counts for any prose
  from `scripts/check_items_live.py`, never from a plan: this branch moved them
  from 13/15 to 22/24 on items and 8/8 to 10/10 on copies.
- **Status:** `linted: make check-deleted` (also inside `make test`, via
  `tests/test_items_live_lint.py`).


## G106 — When a test matches production SQL by its literal text

- **Rule:** a test that identifies a statement by a literal SQL substring —
  a `_install_lock_probe` predicate, a `side_effect` that branches on `"… in
  sql"`, a mock keyed on the query text — is coupled to that statement's
  *spelling*, not its behaviour. Any rewrite of the query silently detaches it.
  Before changing a statement, grep the suite for its text; after changing it,
  re-run the detached test against the **broken** implementation to confirm the
  pin still fails for its own reason (G31), because a predicate that no longer
  matches makes the pin vacuous rather than red.
- **Why:** the failure blames the wrong thing. The test reds on its own
  scaffolding — *"the guard query never ran — the probe did not fire"* — which
  reads as a defect in the code under test, so the tempting fix is to go
  looking at the lock, or to weaken the predicate until it matches something.
  The property being pinned (here: that the duplicate guard reads while the
  write lock is held) is untouched and still correct the whole time. The
  opposite direction is worse and is the reason this is not merely annoying: if
  the predicate had been *loosened* to a substring that still matched, the probe
  would have fired on the wrong statement and the pin would have gone green
  while defending nothing.
- **The fix is the narrow one.** Update the literal to the new spelling rather
  than dropping the table name to make it rename-proof: a table-agnostic
  predicate matches any statement sharing that clause tail, which is the
  vacuous-pin direction above.
- **Evidence:** `feat/soft-delete-seam`, 2026-09-18 (`389e504`). Repointing
  `items` reads onto `items_live` (`b8b09cc`) reddened three G18 lock pins —
  `tests/test_scan_modes.py`, `tests/test_upc_manual_add.py`,
  `tests/test_scan_upc_enrichment.py`, all named
  `test_the_guard_reads_under_the_write_lock` — whose predicates matched
  `"FROM items WHERE isbn = ? AND media_type = ?"` and
  `"SELECT id, title, media_type FROM items WHERE upc = ?"`. Diagnosed as
  scaffolding rather than a transcription error by byte-checking all 172 hunks
  of the repoint first. The three were the only literal-SQL predicates in
  `tests/`. After updating them, the pin was re-verified live by moving
  `BEGIN IMMEDIATE` below the guard SELECT at `app/routers/items.py:492`: it
  reds on `got 'acquired'`, the real G18 property.

  **The counter-case, `feat/soft-delete-copies-seam`, 2026-09-18:** a repoint
  of comparable shape — 23 statements, including a full rewrite of every
  column qualifier in `archive._copies_by_item` — detached **nothing**. The
  Verify script below returned zero both before and after. Run it; do not
  infer either outcome from the size of the diff.
- **Verify:** every literal SQL predicate in the suite still names a statement
  that exists in `app/` —

```bash
python - <<'EOF'
import pathlib, re
app = " ".join(
    re.sub(r'\s+', ' ', p.read_text().replace('"', ''))
    for p in pathlib.Path("app").rglob("*.py")
)
pat = re.compile(r'"((?:SELECT|INSERT|UPDATE|DELETE|FROM|JOIN)\b[^"]{8,})"\s*in sql')
for t in sorted(pathlib.Path("tests").rglob("*.py")):
    for m in pat.finditer(t.read_text()):
        if m.group(1) not in app:
            print(f"{t}: predicate no longer matches any statement in app/: {m.group(1)!r}")
EOF
# any hit is a pin that has silently detached from the code it watches.
```

- **Status:** documented. **Lint candidate** — the Verify script above is the
  lint, near enough; what it cannot decide is whether a detached predicate
  should be re-pointed or the pin deleted.


## G107 — When a read exists to predict a UNIQUE violation

- **Rule:** it reads the **physical table**, not the soft-delete view, because
  the constraint does. A trashed row still occupies its unique slot, so a guard
  that asks "will this insert collide?" must see trashed rows or it will predict
  *no collision* and hand the collision to the database instead. Everything else
  reads the view (**G105**). When one statement answers both kinds of question,
  **split it** — see the worked example below.
- **The three uniqueness rules on `item_copies`** (`app/database.py:291-300`)
  and the reads that mirror them, each allowlisted with its reason in
  `scripts/check_items_live.py`:

  | rule | reads that stay physical |
  |---|---|
  | `UNIQUE(item_id, copy_number)` | `item_copies.py` `sync_primary_location` and `add_copy` (the `MAX` half); `item_merge.py` `_reparent_copies` |
  | `copy_barcode UNIQUE` | `routers/item_copies.py` `_barcode_conflict`; `archive_apply.py`'s import clash read |
  | the literal `copy_number = 1` in the backfill | `item_copies.py` `backfill_legacy_locations`, whose `NOT EXISTS` guard would otherwise pass for an item whose only copy is trashed |

- **A join is part of the read.** `_barcode_conflict` is
  `FROM item_copies c JOIN items i` — **both** physical. Keeping only the `FROM`
  physical does not work: the inner join to `items_live` hides a trashed
  *item's* copy just as effectively, and the insert then fails on the raw
  constraint with a 500 instead of returning the conflict response. This was
  found at plan time and is pinned by
  `test_add_copy_refuses_a_trashed_items_copy_barcode`, which reds on that one
  change and nothing else.
- **The worked example — one statement, both classes.** `add_copy` used to read
  `SELECT COALESCE(MAX(copy_number), 0) AS highest, COUNT(*) AS n FROM
  item_copies WHERE item_id = ?`. `highest` predicts the constraint; `n == 0`
  answers "does this item have a copy at all", which is an ordinary read. Left
  whole on the physical table, an item whose only copy was trashed would get its
  next copy as a **secondary**, leaving the item with no live primary. Split in
  `d80a143`: `MAX` on `item_copies`, `COUNT(*)` on `copies_live`, both inside the
  caller's `BEGIN IMMEDIATE` (**G18**).
- **Cross-plan contract — read this before changing what trashes a copy.** The
  partial unique index `idx_item_copies_one_primary` needs **no** exemption, and
  the three primary-lookup reads that moved to the view
  (`item_copies.py` `sync_primary_location`, `item_merge.py` `_reparent_copies`,
  `archive_apply.py` `_import_copies`) are correct **only because
  `item_copies.trash_copy` demotes a copy in the same statement that stamps
  it** — honoured since `c5a86db`, and pinned by
  `tests/test_trash_funnel.py::TestTheGeminiN1Contract`, which reds on
  `UNIQUE constraint failed: item_copies.item_id` with the demote removed. Any
  other writer of `deleted_at` on a copy must demote too; the source pin in
  `tests/test_item_write.py` keeps that writer set at four functions.
- **There is now a second class, and it must say so at its entry.** Four
  physical reads exist not to predict a constraint but to **find the row the
  view hides**: `restore_copy` (it has to start from the trashed copy),
  `_reparent_copies`' row-selection read (through the view a husk's trashed
  copy stayed parented to it and died in the merge's `ON DELETE CASCADE`), and
  the sync external-id matchers (a trashed twin has to be *seen* to be left
  alone). Each entry's comment says it is **not** the UNIQUE-prediction class,
  because the list reads as uniform and a reader generalising from its
  neighbours would "fix" one by repointing it at the view.
  (`feat/soft-delete-collisions`, 2026-09-21.) The class grew with
  `feat/soft-delete-export` (2026-09-23): the two portable exports that carry
  Trash (the archive's item and copy reads, the CSV export's editor/admin
  branch) and the archive import's trashed-twin lookup. The title pairing
  (`import_pairs.read_library`) is one too. Take the current count from
  `scripts/check_items_live.py`, never from prose (G105).
- **Why:** the failure is a 500 on a path that has a designed, friendly refusal
  a few lines away, and it cannot happen until something starts writing
  `deleted_at` — so it ships green and surfaces in the plan *after* the one that
  introduced it.
- **Evidence:** `feat/soft-delete-copies-seam`, 2026-09-18. The class was named
  in the design plan and derived per-statement at `/impl-plan`; `a95cec0`
  through `2acef76` repointed everything else. `9a85469` pinned each exemption
  by hand-mutating it onto `copies_live` and watching the constraint fire —
  `UNIQUE constraint failed: item_copies.item_id, item_copies.copy_number` for
  the numbering reads, `… item_copies.copy_barcode` for the archive clash read.
- **Reason wording (Households 1b, `3470a651`):** a class-2 allowlist
  reason says which key it predicts. `[class 2: predicts this household's
  UNIQUE; …]` is for the per-household keys, and its statement carries the
  household predicate. `[class 2: predicts a per-item UNIQUE; …]` is for
  `(item_id, copy_number)`. `[class 2: predicts a global UNIQUE; …]` is only
  for `copy_barcode`, `musicbrainz_release_id` and `authors.name_key`. A read
  that exists to *find* a row the view hides is class 1, even inside a
  UNIQUE-predicting function.
- **Verify:**

```bash
python -m pytest tests/test_copies_live_contract.py -q
```

- **A physical read that can match a live row *and* a trashed one must order
  live first** (`ORDER BY deleted_at IS NOT NULL, id`). A `UNIQUE(isbn,
  media_type)` slot does not stop one ISBN being held by a live book and a
  trashed audiobook, so an unordered `fetchone()` picks arbitrarily.
  `_find_item_by_barcode` had no `ORDER BY` for as long as nothing could be
  trashed; the soft-delete flip made it answer "in Trash" over a live row
  (`31ff477`, 2026-09-21, pinned in `tests/test_scan_modes.py::TestScanInTrash`).
- **Status:** documented; census of violations zero (`make check-deleted`).
  Not a lint candidate — only a human can say whether a given read exists to
  predict a constraint or to answer a question about the collection.


## G108 — When a mutation check passes, suspect the check before the code

- **Rule:** a mutation that leaves the suite green has told you one of two
  things, and they are not the same: the code is unprotected, or **the test
  you aimed at cannot see that line**. Find out which before recording either.
  Re-aim at the statement the property actually depends on, and if the plan
  named the mutation, treat the plan's claim as the thing under test too.
- **Why:** a green mutation reads as "nothing pins this", which invites either
  writing a redundant test or shrugging and moving on. Both are wrong when the
  real cause is that the property has a second guard upstream, or that the
  scenario never reaches the mutated branch. Three instances in one run, each
  a different shape:
  - **The test never reached the line.** `/run-plan` for
    `tags-retire-kids-book` predicted "remove the scan route's
    canonicalisation → the pre-seeded-duplicate test reds". It did not, and
    neither did removing `detect.py`'s. The ISBN path's duplicate guard keys
    on `detect`'s *resolved* type, and an unrecognised hint already resolves
    to `book` for an ISBN barcode — so the outcome was identical either way
    and the test was **vacuous for the property it claimed**. The
    discriminating site was `/api/items/manual`, which runs no detection at
    all: removing its canonicalisation reds with
    `UNIQUE constraint failed: items.isbn, items.media_type`.
  - **A second defence absorbed it.** Dropping the NOCASE tag dedupe in
    `archive.py` (since F-3 part 1, `archive_apply.py`) stayed green,
    because the same task had switched the create path to
    `INSERT OR IGNORE`. Neither alone is load-bearing; removing
    **both** reproduces the `item_tags` primary-key violation. Record the
    mutation as the pair, not as one.
  - **The scenario lacked the state.** Pointing `_retire_kids_book`'s twin
    lookup at `items_live` passed, because the suite had a trashed *kids row*
    and no trashed *twin* — the one case the physical read exists for (G107).
  - **A parse guard absorbs an identity check.** `feat/tmdb-tv-and-identity`
    T1/T2 (`a9038a71`, `f8795d27`): with `_identified` removed from
    `tmdb.movie_details` / `tv_details`, the `{}`, no-`id` and list-body pins
    stayed green — the payload then reads `data["id"]`, and the parse
    `except` turns the `KeyError` into the same `transport_failed`. Only the
    other-id and string-id pins depend on the check; record the mutation that
    way, not as "five pins red".
- **And a mutation that reds for the wrong reason proves nothing either.**
  Deleting the `NULLIF`s from the same step's `UPDATE` left
  `SET media_type = 'book', WHERE id = ?` — a syntax error — and reddened 11
  tests that had nothing to do with blank identifiers. Rewritten as
  `isbn = isbn, upc = upc` it reds exactly the two blank-identifier pins. This
  is **G17's rule applied to mutations**: run the broken version and read the
  failure before trusting it.
- **Evidence:** `feat/tags-retire-kids-book`, 2026-09-18 — `7cb3191` (the
  scan/manual finding, with each test's docstring naming which kind of pin it
  is), `c56015e` (the archive pair), `144d4a7` (the trashed twin, and the
  malformed `NULLIF` mutation).
  `feat/reading-life-dnf-paused`, 2026-12-07 — `f8cedbb5`: a test that
  `options()` yields `READING_STATUSES` in order, written against the tuple
  itself, stayed green when the mutation dropped `"dnf"` from that tuple —
  the expectation shrank with the code. Pinning a **domain** against itself
  is the same shape: compare to a spelled-out literal list.
- **Verify:** judgement. When a mutation comes back green, ask which of the
  three shapes above it is before writing anything down.
- **A later fix can disarm an earlier pin, so re-run its mutation after.** On
  `feat/soft-delete-collisions` (`16c0fc7`, 2026-09-21), `claude-R3` made a
  sync result's `item_id` load-bearing: the loop read it after counting, so a
  missing key would error every trashed item. A *later* fix in the same task —
  skip the cover ingest for an `in_trash` result — removed that read, and the
  loop-level pin went vacuous: dropping the key left it green. The mutation
  caught it only because it was run after both changes, not when the pin was
  written. The shape was still held at the persist level; the loop pin's
  docstring had been claiming a guarantee it no longer gave.
- **Five more vacuous shapes, all from that branch**, each caught by a mutation
  that stayed green:
  - *A seed helper that silently produces nothing.* `insert_item` mints a
    primary copy only when the item has a location, so an unlocated seed has no
    copies, `_primary_id` returns `None`, and the most important pin in the
    file passed while trashing copy `None`. Assert the seed exists.
  - *An absence check after a cascade.* "No row still references the husk" is
    true whether the row was **moved** or **destroyed** by `ON DELETE CASCADE`.
    Pair it with a row-count conservation check.
  - *A counter added beside existing ones.* Two modes counted a restored row
    differently (disjoint in one, doubled in the other) and each mode's own
    pins passed. Pin that the counts **partition** the input, per mode.
  - *An unordered `LIMIT 1` that happens to be right.* A live-wins pin passes
    against a missing `ORDER BY` if the live row has the lower rowid. Seed the
    losing row first. The same rowid luck hides a dropped **tie-break**: with
    `ORDER BY title COLLATE NOCASE, i.id`, deleting `, i.id` stays green,
    because SQLite walks `idx_items_title`, whose entries already tie on
    rowid. No seed order makes that removal red. Mutate the tie-break to
    `random()` or `i.id DESC` instead, and keep `i.id` as the stated
    contract (`a5312d4f`, 2026-11-28, share paging, #209).
  - *A mock whose premise is wrong.* A "provider must not be called" stub on a
    re-add path failed loudly because the guards correctly miss a trashed row
    and the lookup does run; stub it with a *different* value instead, so
    "shows the stored row" is an assertion and not a tautology.
- **A presence check that the page chrome satisfies.** The render census
  (`tests/test_feature_sweep.py`, `8e4ec83`, 2026-09-28) first counted every
  URL attribute on a page. The nav bar links `/series`, `/stats`, `/store`,
  `/discover` and the rest on **every** page, so the "each swept feature
  renders with everything on" half was true for every tab feature no matter
  what the page body did. Exclude the chrome (nav links carry
  `data-nav-tab` / `data-nav-menu-tab`) from a presence half, and keep it in
  the absence half, where it is a real check.
- **Status:** documented. Not a lint candidate — whether a mutation aimed at
  the right line is a judgement about intent.

## G109 — A column added to a MIGRATION_TABLES-managed table above version 21

- **Rule:** adding a column to a table that `MIGRATION_TABLES` creates — not
  `SCHEMA` — breaks every legacy-database fixture that builds itself from the
  **current** `MIGRATION_TABLES` and then runs `_run_migrations`. Build such a
  fixture from the bootstrap SQL *as it was before* the migration under test:
  `tests/conftest.py::bootstrap_sql_before(up_to)` does it, deriving the strip
  from `MIGRATIONS` so the next column strips itself.
- **Why:** `_is_benign_migration_error` forgives `duplicate column name` only
  for versions `<= _PRE_ATOMIC_MAX_VERSION` (21). Every column previously added
  to such a table — 16-19 on `series_meta` — sat under that amnesty, so a
  fixture could run the current CREATE and have the redundant ALTER waved
  through. Migration **39** (`tags.media_type`) is the first one above the
  line, and there the same fixture raises instead. This is G98's rule met from
  the column side rather than the table side, and the cost of not knowing it is
  a red gate that looks like a defect in the new migration.
- **The real bootstrap paths are unaffected, and that is worth checking rather
  than assuming.** A fresh install skips the ALTER as benign and takes the
  column from the CREATE; a real upgrade runs the ALTER against a table that
  lacks it. Both were verified against a copy of a real v38 database before the
  fixtures were touched — which is what made it safe to fix the fixtures rather
  than widen the classifier.
- **Do not widen `_is_benign_migration_error` to make this go away.** Forgiving
  `duplicate column name` for MIGRATION_TABLES-managed tables would be tidy and
  would also weaken a guard on the one path that is irreversible against a real
  collection, to fix a problem that exists only in test fixtures.
- **Evidence:** `1d8278b` (2026-09-18, plan `tags-retire-kids-book` T2). Eight
  tests across `test_items.py` and `test_lists_migration.py` went red on
  migration 39; the derived helper fixed all eight and left
  `item_copies.position_order` alone, since a MIGRATIONS-only column (31, 37,
  38) is never in the CREATE to begin with.
- **Verify:** the helper is a no-op at the current head and really strips below
  it —

```bash
python3 -c "
import sys; sys.path.insert(0,'.')
from tests.conftest import bootstrap_sql_before
from app.database import MIGRATION_TABLES
assert bootstrap_sql_before(39) == MIGRATION_TABLES
assert 'media_type' not in bootstrap_sql_before(38).split('CREATE TABLE IF NOT EXISTS tags')[1].split(');')[0]
print('OK')"
```

- **Key rebuilds too (Households 1b, `f065955e`, 2026-11-30):**
  `bootstrap_sql_before(n)` also reverses every Python migration step above
  `n` that edited a `MIGRATION_TABLES` copy. A step carries its edit as
  attributes (`copy_edit = (old, new)`, or `.table` naming a `KEY_SPECS` entry
  with `copy_old`/`copy_new`), and the pre-pass asserts the new text is present
  before swapping it back. A new rebuild step that edits a copy without those
  attributes leaves every pre-`n` fixture built with the new key.
- **The derivation defeats a "delete the migration entry" mutation.** Because
  the strip list comes from `MIGRATIONS`, deleting entry `n` to prove an
  upgrade test also stops the helper stripping that column, so the "legacy"
  fixture already has it and the test fails on its precondition, not on the
  missing column — red, but for the wrong reason (G31). A fixture that backs a
  mutation of its own entry also strips the column lines by name (a no-op
  while the entry exists), and a separate test pins the helper alone.
  Evidence: `2e81bd4f` (2026-12-04, plan `share-links-expiry` T1,
  `tests/test_share_links_migration.py::_bootstrap_sql_before_109`).
- **Status:** documented. Not a lint candidate — which cutoff a fixture is
  claiming to represent is intent, not a grep.
- **A fresh boot replays the numbered entries; it does not skip an ALTER as
  benign (Hardcover sync v2 T1, `99f5536e`, 2026-12-11).** For a table a
  numbered entry creates (`user_reads`, entry 115), a fresh database runs
  `SCHEMA`, then `_backfill_versions` replays every entry in order, so a
  later `ALTER … ADD COLUMN` succeeds against entry 115's table and the
  `MIGRATION_TABLES` copy is an `IF NOT EXISTS` no-op. The copy still has
  to carry the column (schema parity, current-copy fixtures). An **index**
  on the new column also lives in `MIGRATION_TABLES`, and
  `bootstrap_sql_before(n)` drops a later index line that names a column it
  stripped (plan-review codex R5); an index on columns the cutoff already
  has is kept, or the pre-115 fixture loses 116-118.

## G110 — A delegated task's explanatory prose can invent a fact the gate cannot see

- **Rule:** when a subagent writes or extends one of this repo's *why*
  docstrings, module headers or long code comments, **read the factual claims
  in the prose as carefully as the code** — specifically any claim about what
  else in the tree consumes, enforces or depends on the thing being written.
  The gate has no opinion about prose. Check each named consumer exists and
  does what the sentence says, or cut the sentence.
- **Why:** this codebase deliberately favours docstrings that explain *why*,
  with concrete cross-references ("`make css` stamps it; `make checks-fast` and
  `tests/test_store.py` verify it"). That house style is worth keeping, and it
  is also a standing invitation for a model to produce one more plausible
  cross-reference than it has evidence for — the invented one is formatted
  identically to the true ones, sits beside claims that *are* true, and is
  invisible to `make test`, every lint, and `make checks`. It then ships: these
  files are published to the public repo, and a wrong "X depends on this"
  sends the next reader to look for something that was never there.
- **Evidence:** `362932f` (2026-09-19, plan `pr-generated-assets` T1). The
  `sonnet` subagent's new `scripts/ci_context.py` docstring justified the
  module by naming its consumers, and listed "the Alpine-CSP lint's own
  generated artifacts" among them. That lint has no generated artefact and no
  pull-request downgrade; the real consumers were `stamp_sw_version.py --check`,
  its pin in `tests/test_store.py`, and the `css` job's comparison. Everything
  else in the task was correct, the full gate was green, and the sentence was
  caught only by the orchestrator reading the diff. The subagent's own
  "Surprises" section reported none — it did not know it had invented it.
  **Again on `feat/issue-191-game-title-match` (2026-11-24), with the brief
  asking for exactly this check:** T1's subagent wrote a `strip_game_words`
  docstring claiming the helper was "used on both sides of a game title
  comparison" — true only after the *next* task — and its report said it had
  removed the claim. The diff still carried it (cut before `1d020e0`). T2's
  subagent wrote a guard that let the stripped path agree under an empty
  F1, contrary to the plan's fail-closed list, while reporting the list met.
  **A subagent's list of checks it ran is a self-report too**: read the diff
  for the specific sentence or branch it says it fixed.
- **The asymmetry that makes this worth an entry:** a wrong *line of code* has
  many chances to be caught — a test, a lint, a reviewer, production. A wrong
  *sentence about the code* has exactly one: somebody reading the diff. So the
  prose in a delegated diff deserves more scrutiny per line than the code does,
  which is the opposite of how a diff is normally read.
- **Verify:** judgement, but bounded — for each cross-reference a new docstring
  makes, grep the thing it names:

```bash
# e.g. for a docstring claiming check X consults this module:
grep -rn "ci_context" scripts/ tests/ .github/workflows/
```

- **Status:** documented. Not a lint candidate — no checker can tell an
  invented cross-reference from a true one; that is the whole difficulty.
  The countermeasure is procedural: `/run-plan`'s diff review reads the prose,
  and a subagent brief that asks for a *why* docstring should say that every
  cross-reference in it must be one the author verified.

## G111 — When automation takes over a hand step, its warning is not moot until the automation is *ahead* of the risk

- **Rule:** moving a manual step into CI does not license deleting the warning
  about what the manual step protected against. Ask **when** the automation
  acts relative to the risk. CI that reacts to a push lands *after* that push,
  so anything reading the tree in between still sees the unprotected state.
  Keep the warning and re-attribute it — say what now closes the window, and
  what is still exposed inside it — rather than dropping it.
- **Why:** a hand step and a CI job that run "the same command" are not
  interchangeable. The hand step runs *before* the thing it protects; the CI
  job runs *after* the thing that triggers it. Everything that reads the tree
  during that gap — a tag, a release build, a clone, a branch cut — sees the
  state the warning described. The deletion looks obviously correct while you
  are holding the new mechanism in your head, which is exactly when the docs
  task runs.
- **Evidence:** 2026-09-20, plan `ci-restamp-on-main` T2. The `restamp` job
  now rebuilds and commits `static/css/app.css`, `SW_VERSION` and the README
  badges on every push to `main`. The docs task dropped
  `docs/development.md`'s clause "a release that skips `make css` ships a page
  with missing styles and an unstamped `SW_VERSION`", reporting it as made
  moot by the new job — a judgement it flagged in its own report, so it was
  reasoned about rather than missed. It is not moot: `restamp` commits after
  the push, so a `v*` tag placed on `main` before the restamp lands still
  builds the Docker image from the stale stylesheet. That exact gap is why the
  same plan's T3 added a tip check to release step 6 — the mitigation lives in
  the unpublished repo-root `CLAUDE.md`, which no reader of the public page
  can see. Restored with the attribution corrected, in `84031a2`.
- **The general shape, worth checking for directly:** automation that is
  *eventually* consistent replaces a guarantee with a window. Name the window.
  "CI keeps `main` current" is true and is not the same claim as "`main` is
  always current".
- **Verify:** for each warning a docs task proposes to delete because new
  automation covers it, answer in one sentence: *what reads this state between
  the trigger and the automation's write?* If the answer is "nothing", delete
  it. If the answer names anything — a tag, a build, a clone — keep it.
- **Status:** documented. Not a lint candidate — the deleted sentence is
  correct prose either way, and no checker knows what a warning was protecting.
  Closest sibling is `G79` (a docs task's blind spots) and `G110` (a delegated
  task's prose asserting more than it checked); this one is neither a missed
  copy nor an invented fact but a **defensible-looking deletion**, which is why
  it gets its own trigger.

## G112 — When calling a helper that opens its own `get_db()` connection

- **Rule:** before calling it, ask **whose transaction holds the rows it
  reads**. A helper that opens a second connection sees only what has been
  *committed*. It is correct after the caller's `with get_db()` block has
  closed, and silently wrong inside it — it reads the pre-transaction state,
  answers from that, and nothing raises. If the caller is mid-transaction, read
  on the caller's connection instead.
- **Why:** the helper's signature does not say which it needs, and the same
  helper is right at one call site and wrong at the next.
  `restore_report.keeps_stored_cover(item_id)` asks "was this row restored,
  and does it already have a cover?" on its own connection. Every scan, intake
  and Hardcover caller was safe, because each ran it after the insert funnel's
  block had committed. `archive.apply_plan` runs a **whole import as one
  transaction** — so from a second connection the just-restored row still reads
  as trashed, the helper answers False, and the archive's cover overwrites the
  user's. A mutation would not catch it: the helper "works". It is also the
  mirror of **G3**, which is the same second connection *blocking* on a write
  lock rather than reading around it.
- **Evidence:** `feat/soft-delete-collisions`, 2026-09-21 (`080db1e`) — caught
  in orchestrator review before the first run, not by a test; the archive reads
  `cover_path` on `db` with a comment saying why.
  `tags_svc.attach_defaults` (`f6e03f1`, 2026-09-22) was briefly a third,
  writing one; it was removed the same day because a second transaction after
  the item's commit could fail and leave an untagged item (G118).
- **Verify:** for a helper under `app/services/` that opens `get_db()`, grep
  its callers for ones inside a `with get_db() as db:` block —

```bash
grep -rn "keeps_stored_cover\|restored_card" app/ | grep -v "def "
```

- **Status:** documented. Lint candidate in principle — a call to a known
  self-connecting helper lexically inside a `with get_db()` block is
  mechanically findable — but the helper list would have to be maintained.

## G113 — When a plan, a review or a sweep hands you an enumeration

- **Rule:** treat the list as a **floor, not an inventory**. Before relying on
  it, read the code around each named site for its siblings, and for a
  *function* named as a sweep trigger, open that function's callers directly
  rather than trusting a pattern grep to find them.
- **Why:** measured on one plan (`feat/soft-delete-collisions`, 2026-09-20/21),
  every enumeration that was checked turned out short:
  - T1 named **2** hard-delete absence assertions to re-aim; the sweep found
    **7**, including a second `_copy` helper in a different file.
  - Plan-review `claude-R8` named **2** add paths that would overwrite a
    restored row's cover; there were **5** — two on paths the same review
    listed as already correct.
  - The plan's own sweep grep, `FROM items WHERE`, could not match
    `cleanup_excluded_libraries`' pin at all: its `SELECT` carries no `WHERE`.
    The function was named as a trigger; the grep was written for SQL shape.
  - A review said an update path "can carry all three" identifiers; reading
    `_dedupe_lookup` showed only one of the three could ever reach it.
  None of these was a careless review. An enumeration is written from the
  sites someone looked at, and the misses are the ones nobody opened.
- **Evidence:** the tracker NOTEs on T1 (`0d67f62`), T7 (`e858c8c`), T8
  (`792f33d`) and T12 (`080db1e`). Again on `feat/soft-delete-trash`
  (2026-09-21): the plan named **3** `delete_copy` test callers to re-aim and
  there were **8** (caught by the prep review); the remove-copy confirm lived in
  a different template from the one named; a hard-delete pin in
  `tests/test_tags.py` was on no list at all (`1ba6e7f`); and the Komga/RomM
  docs the plan told T9 to amend describe a cleanup those integrations do not
  have. Again on `feat/issue-119-square-music-covers` (2026-09-26): the plan
  named ~20 renderers of `fragments/scan_result.html` and the grep found
  **69** (19 could reach the cover, 44 could not — classifying them was the
  work); `cover_search.html` had a fifth context, `cover_review_page`, that a
  prep review caught (`faa13c1`).
- **Verify:** judgement. When you tick off a named list, write down how many
  sites you found beside how many were named.
- **Status:** documented. Not a lint candidate.

## G114 — When a row can be hidden instead of deleted, and a child keeps its foreign key

- **Rule:** a child column pointing at a soft-deletable row no longer means
  "that row exists and can be shown". Every consumer that **links, renders or
  acts on** the child's foreign key must key on a join to the live view
  (`LEFT JOIN items_live i … i.id AS live_item_id`), not on the child's own
  column. Walk the consumers — templates included — before the flip, not
  after.
- **Why:** the hard delete used to null or cascade the child, so "the FK is
  set" and "the parent is live" were the same fact and every template could
  test either. Soft delete splits them silently: the query already joins the
  live view for its *columns*, so it looks correct, while the template tests
  the *child's* id and renders a link to a page that bounces to Browse. No
  test fails, because no test ever had a trashed parent to render.
- **Evidence:** `feat/soft-delete-trash` T4 (`1ba6e7f`, 2026-09-21).
  `delete_item` stopped nulling `scan_log.item_id` by design; the recent-scans
  strip's SELECT joined `items_live`, and the plan read that as "already
  handled" — but `fragments/recent_scans.html` linked on `scan.item_id`. Found
  in orchestrator review while re-aiming a pin; fixed with `live_item_id` and
  pinned in `tests/test_items.py::TestDeleteItem`.
- **Verify:** for each child table whose FK survives a soft delete, grep its
  render sites for the raw column:

```bash
grep -rn "scan\.item_id\|sl\.item_id" app/templates/ app/routers/
# every hit that builds a link or a cover URL must read the live join instead
```

- **Status:** documented. Only `scan_log` keeps its link today (every other
  child is `ON DELETE CASCADE` and simply stays hidden with its parent).

## G115 — When the code under test swallows exceptions, and the pin stubs a callee to raise

- **Rule:** a pin of the form "patch X to raise; the request still succeeds,
  so X was not called" is **vacuous** when the caller wraps X in `try/except`.
  The raise is caught, the response is the same either way, and the pin
  cannot go red. Record calls instead (`calls.append(...)`) and assert the
  list is empty.
- **Why:** a caller that degrades gracefully is the right design — a banner
  that fails to load must never take the page down — and that is exactly the
  shape that defeats the stub. The mutation test is what catches it: move the
  guard and the pin stays green.
- **Evidence:** `feat/soft-delete-trash` T7 (`36f3a2b`, 2026-09-21). The plan
  asked for "patch `trash.nag_state` to raise, render, 200" to prove a
  non-admin render reaches no Trash code; the `TemplateResponse` wrapper
  catches any Trash failure. Rewritten to record calls; the mutation (role
  check moved from the wrapper into `nag_state`) then went red.
- **Verify:** for a pin that stubs with `side_effect=`/a raising lambda, check
  whether any frame between the request and the stub has an `except
  Exception:`. If one does, the pin must assert on calls, not on the status.
- **Status:** documented. Lint candidate in part — a raising stub in a test
  whose target module contains `except Exception` is findable, but whether the
  frame is on the path is not.

## G116 — When adding a text field to a form that has no submit button

- **Rule:** check whether the form relies on **implicit submission** — Enter in
  its one text field submitting it. A form with no submit button submits on
  Enter only while it has **exactly one** field that blocks implicit submission
  (text, search, email, number, …). Add a second — including one outside the
  form but associated with `form="…"` — and Enter silently does nothing. Give
  the form a default button (`<button type="submit" class="sr-only"
  tabindex="-1" aria-hidden="true">`, not `display:none`), and stop Enter in
  the new field if Enter there should not submit.
- **Why:** nothing errors and nothing posts, so the break is invisible to the
  unit suite (it posts directly) and to any E2E test that clicks rather than
  presses Enter. The Scan and Shelf Fill barcode forms are exactly this shape:
  a USB scanner types the code and sends Enter, so the primary intake path
  depends on it.
- **Evidence:** `feat/tags-scan-defaults`, 2026-09-22. T5 added
  `#default-tags` inside the scan form and T6 added it to Shelf Fill via
  `form="shelf-fill-form"`. 17 E2E tests went red, all timing out after
  `press("#isbn-input", "Enter")`, and none of them tests tags. The plan's
  only mid-run E2E pass sat at the Phase 1 boundary, *before* the frontend
  tasks, so the break surfaced only in T7's run. Fixed in `dc571c4`; pinned
  by `test_shelf_fill_enter_submits_with_default_tags` and
  `test_enter_in_default_tags_does_not_submit_a_scan`, both mutation-checked.
  Shelf Fill had no E2E coverage at all until then.
- **And for plans:** a task that adds a control to a page an E2E suite drives
  should run that page's E2E file in its own gate, not wait for a phase
  boundary placed before it.
- **Verify:** every `hx-post` form with more than one text-like control has a
  submit button:

```bash
grep -n 'type="submit" class="sr-only"' app/templates/scan.html app/templates/shelf_fill.html   # expect 1 each
```

- **Status:** documented. Lint candidate: "a `<form>` whose text-like
  controls, counting `form=`-associated ones, number two or more has a submit
  button" is mechanically checkable per template, except for controls that
  Alpine adds at runtime.

## G117 — When a plan or test expects an anonymous `/api/` request to get a 401

- **Rule:** it gets a **303 to `/login`**. `AuthMiddleware` (`app/main.py`)
  redirects any request without a session before the route's
  `require_role` dependency runs, so `_raise_auth_required`'s `/api/` 401 is
  reached only when a session exists but no longer resolves to a user. Pin it
  with `follow_redirects=False` and assert on `location`. Otherwise TestClient
  follows the redirect and the test reads the login page's **200**.
- **Why:** `auth.py`'s own branches say 401 for `/api/`, so reading the
  dependency alone gives the wrong answer. A test that asserts only "not 200"
  misses it too, while one that asserts 401 fails with a confusing `200 == 401`.
  Every new role-checked route asks this question, so the risk-floor item of
  every such plan hits it.
- **Evidence:** `feat/tags-scan-defaults` T1 (`f6e03f1`, 2026-09-22). The
  impl plan specified "Unauthenticated gets 401" for `GET /api/tags`; the
  first run of the test read 200.
- **With zero users the redirect is to `/setup`, not `/login`.** The same
  middleware sends every request to the wizard until an account exists, and
  the bare `client` fixture starts with none. An anonymous pin therefore
  needs a user in the DB — request `admin_user` beside `client` — or it
  asserts the setup redirect (`feat/feature-profiles-wizard` T3, 2026-09-29).
- **A signed-in user below a *page's* role gets 303 to `/browse`, not 403.**
  `require_role` answers a non-`/api/` path with the redirect home (as
  `/settings` does for an editor); only the `/api/` routes answer 403. Plan
  `duplicate-audit` T4 specified "editor gets 403 on `GET /duplicates`" and
  the probe read 303 (`69b0121`, 2026-10-21). Pin the page with
  `follow_redirects=False` and `location == "/browse"`.
- **An htmx request gets 401, not the 303.** With an `HX-Request` header the
  same middleware answers `401` + `HX-Redirect: /login` with an empty body, for
  any path but `/login` (`auth.auth_required_response`; `ea346a05`, 2026-12-18).
  A test that sends the header and expects 303, or the other way round, fails.
- **`/api/v1/` answers 401 JSON, never the 303.**
  The bearer branch in `AuthMiddleware` (`_is_v1`) refuses a v1 request with
  no cookie and no token with `401` + `WWW-Authenticate: Bearer`, and a bad
  token the same way. A good token that may not write, or a method other than
  GET, HEAD or POST, gets a `403` JSON (0.181.0). Every other `/api/` path keeps the
  redirect, so a route moved under `/api/v1` changes its anonymous answer
  (`feat/homelab-citizen` T6, `4e5f780`, 2026-10-27).
- **A stream request gets 200 and an error frame, never the 303.** With
  `Accept: text/event-stream`, a GET under `/api/` (not `/api/v1`) that is
  signed out, in no library, refused by the proxy sign-in, below its role or
  over the limit answers one `{"type":"error"}` frame (G125;
  `auth.is_stream_request`, plan `refused-streams-say-why`, 2026-12-29). With
  zero users it is still the `/setup` redirect. A test that sends the header
  and expects a 303 or a 403 fails.
- **A signed-in user in no library** gets a **403 page** on a navigation
  (`no_library.html`) and the plain-text `403 No library membership` on
  `/api/` or an htmx request. `/logout` and `/join/…` stay reachable.
  `require_server_admin()` refuses in exactly `require_role`'s shapes
  (Households 2a, `bbc342e3` and `3eaa9156`, 2026-12-01).
- **Verify:** `grep -n 'RedirectResponse(url="/login", status_code=303)' app/main.py`
  still finds the anonymous branch in `AuthMiddleware` (below its
  `if not user and (path not in _SKIP_AUTH_PATHS …)`), and `grep -n "def _is_v1" app/main.py` still names the
  one prefix that answers 401 JSON instead. The htmx branch is the
  `return auth_required_response(request)` above that redirect.
- **Status:** documented.

## G118 — When a response-required write runs after the primary row commits

- **Rule:** if the response promises that two writes happened as one user
  action, commit them on the same connection and in the same transaction. A
  post-response hook is fine only for optional enrichment whose failure is
  surfaced, or when the first transaction writes a durable, idempotent
  recovery record.
- **Why:** a second transaction can fail after the first is permanent. The
  request answers 500 over data that exists in a narrower state than promised,
  and the natural retry rarely replays the second write: duplicate detection
  returns early, an importer skips rows it already has, and an identifier-less
  add files a second row.
- **Evidence:** `feat/tags-scan-defaults` diff review (codex, 2026-09-22).
  `tags_svc.attach_defaults` opened its own connection after Scan, manual and
  catalog adds committed, and Photo Intake tagged in one block after every
  row's commit. A real SQLite writer lock produced `first_status=500
  item_committed=True tag_rows_after_failure=0`; retrying a title-only manual
  add made two items. Fixed by `tags_svc.default_tags(raw)`: an add route
  wraps its insert in the block and `insert_item` attaches the tags on the
  inserting connection.
- **Verify:** force the second write to raise, then inspect the database and
  retry the same action. Neither the row nor the association may have
  committed, and the retry must file both. Asserting only the response status
  misses the persistent partial state — see
  `tests/test_tag_defaults.py::TestTagWriteFailureLeavesNoPartialItem`.
- **Status:** documented; pinned for Scan, manual add and Photo Intake.

## G119 — When adding a static path beside a dynamic one on a router included later

- **Rule:** check the application's **final** route order, not the decorators
  in the file you are editing. A path parameter's type annotation
  (`item_id: int`) is validation that runs *after* Starlette has chosen the
  route — it does not stop `/items/bulk-tags` from matching
  `/items/{item_id}`. The first route whose path and method fully match wins,
  and routers are matched in `app.include_router` order. Register the static
  route first: move its router's `include_router` ahead of the dynamic
  route's router, or put the route in the same router above the dynamic one.
- **Why:** the match is decided before the parameter ever converts, so the
  wrong handler answers — here with a 422 path-validation error, which reads
  like a bad request body rather than a routing mistake. A request-level test
  catches it but does not name the cause.
- **Evidence:** `feat/tags-manage-and-apply`, 2026-09-23. `POST
  /api/items/bulk-tags` was planned on `tags.router`, included after
  `items.router`, whose `POST /items/{item_id}` took the path first (found by
  the codex plan review, R1). Fixed in `265ae34` by including `tags.router`
  before `items.router`; `tests/test_bulk_tags.py::test_route_order_reaches_the_bulk_tags_handler`
  pins it.
- **Verify:** build an HTTP scope for the method and path, walk
  `app.router.routes`, and take the first `route.matches(scope)[0] ==
  Match.FULL`; its endpoint must be the handler you meant.
  ```bash
  grep -n 'include_router' app/main.py
  grep -n '@router\.\(get\|post\|put\|patch\|delete\)("/[a-z_-]*/{' app/routers/*.py
  # a static sibling of any hit must be matched before it
  ```
- **Status:** active. Lint candidate: a test that walks every static route and
  asserts no earlier route fully matches it.

## G120 — When a test edits a user's row while holding that user's session

- **Rule:** decide what the edit does to the session before writing the
  assertion. The session resolves from the `users` row on every request, so a
  direct `UPDATE users` changes the fixture's own client: a new
  `token_version` or `username` ends the session (a 303 to `/login`, or an
  HTML page where the test expected JSON), and a new `role` or
  `display_name` takes effect on the next request. When the edit is only
  set-up for something else, re-mint the cookie at the new version with
  `create_token(..., token_version=<new>)` and set it on the client.
- **Why:** before `bf643eb` the role and display name came from the JWT claims,
  so an `UPDATE` of them was invisible to a live session, and only a version
  bump ended one. Tests written against that model now fail with a
  `JSONDecodeError` on a response that is really the login page.
- **Evidence:** `d52baec`, 2026-09-24. The restore pins bumped the live
  admin's `token_version` to set up the scenario, and the restore request
  itself was bounced to `/login` until the cookie was re-minted at that version.
- **Since Households 2a (`3eaa9156`, 2026-12-01) the role is the active
  library's membership row**, not `users.role`. An `UPDATE users SET role`
  no longer changes a gate (it is a legacy mirror kept for one release).
  Promote or demote through `household_members.role`, and the instance duties
  through `users.is_server_admin`. Both take effect on the next request, and
  neither bumps `token_version` — except the Users tab's server-admin toggle,
  which does bump it on purpose. `tests/conftest.py::signed_in(client, user)`
  re-mints at the row's version.
- **Verify:** the row is the identity and the membership is the role:
  ```bash
  grep -n '"SELECT username, display_name, token_version, language, is_server_admin, managed "' app/auth.py
  grep -n "def resolve_memberships" app/auth.py
  ```
- **Status:** documented.

## G121 — When a fixed-width `<img>` sits in a narrow padded box (a table cell above all)

- **Rule:** Tailwind's preflight gives every `img` `max-width: 100%`, so a
  `w-8` image in a cell whose *content* box is narrower than 32px is squeezed
  to fit — the width class loses silently, and `object-cover` hides the
  distortion by cropping. Add `max-w-none` to a thumbnail whose width is the
  design, and measure it (`getBoundingClientRect()`), not its class.
- **Why:** a `<div>` placeholder with the same `w-8` is *not* capped and
  widens the cell instead, so the covered and coverless rows of one table
  disagree, and nothing in the markup looks wrong.
- **Evidence:** the Browse list view's cover cell is `w-10 px-3` (16px of
  content). Its `w-8 h-12` thumbnail rendered **16×48** on `main` for every
  book — found only when #119's T9 measured a square record at 16×16 instead
  of 32×32. Fixed in `d8fb89e` (2026-09-26), pinned by
  `tests/e2e/test_cover_shape.py::test_browse_list_thumbnails`.
- **Verify:** `grep -n "max-w-none" app/templates/fragments/item_row.html`
  (expect the cover `<img>`), and the E2E above.
- **Status:** documented. Other `w-8`/`w-10` thumbnails in padded cells
  (`stats.html`, `related_media_panel.html`) were not measured.

## G122 — When writing an `hx-disabled-elt` selector list that names the control itself

- **Rule:** Never put `this` inside a comma list. In the vendored htmx 2.0.4,
  `hx-disabled-elt="this, #other"` disables `#other` only: the list goes to
  `querySelectorAll` whole, where `this` is a tag name that matches nothing.
  Bare `this` works, and so does `find a, find b`. To name the control and
  something else, give the control an id and list both ids. Since #118, a
  click-triggered htmx button needs no `hx-disabled-elt` of its own: the busy
  listener in `static/js/app.js` disables it, so use the attribute only for
  the *other* elements (inputs) that must lock during the request.
- **Why:** it fails silently. The request succeeds, the input greys out, and
  the button stays live, so a double click posts twice. Nothing but a
  held-response E2E test sees it.
- **Evidence:** `item_edit.html:201` (Use URL) shipped with
  `"this, #edit-cover-url"` and was never guarded. Found by #118's T2
  (`tests/e2e/test_busy_controls.py`), probe in
  `.devdocs/archive/completed/plan-issue-118-busy-controls-probes/`; the busy
  listener now guards it (`1f95ca4`, 2026-09-26).
- **Verify:** only the known, now-guarded instance has `this` in a list; must print exactly
  `app/templates/item_edit.html:201` and nothing else:

```bash
grep -rnE 'hx-disabled-elt="[^"]*,[^"]*"' app/templates | grep -w this | cut -d: -f1,2
```

- **Status:** documented. The one live instance is harmless now that the
  listener guards the button; the Verify line stops a new one.

## G123 — When a unit test's result depends on the request scheme

- **Rule:** The shared `client` fixture (and `admin_client`/`editor_client`/
  `viewer_client`, which wrap it) is `TestClient(app, base_url="https://testserver")`.
  A relative URL is therefore an **https** request. Any test whose assertion
  depends on the scheme — the cookie's `Secure` flag, HSTS, and later OIDC
  redirect URIs (#89) — names it explicitly on **both** branches:
  `client.get("http://testserver/...")` and `client.get("https://testserver/...")`.
  Read `Secure` from `resp.headers.get_list("set-cookie")`; the httpx jar hides it.
- **Why:** Starlette's `TestClient` defaults to `http://testserver`, so it is
  natural to assume a relative request is plain HTTP. Here it is not. A test
  written on that assumption runs the https branch twice and passes, or
  asserts "absent over http" against an https response and fails for the
  wrong reason.
- **Evidence:** #124's implementation plan claimed the unit client "speaks
  `http://testserver`" in two places. The Codex plan review caught it
  (R1, `.devdocs/archive/completed/plan-issue-124-optional-tls-review-codex.md`)
  before any code existed. The tests landed with explicit URLs in `fbf944c` and
  `179cfa3` (2026-09-26), and a `secure = True` mutation turns every `http` case red.
- **Verify:** the base URL is still https, and the scheme-dependent tests still
  name both schemes:

```bash
grep -n 'TestClient(app, base_url=' tests/conftest.py
grep -cE '(http|\{scheme\})://testserver/' tests/test_auth_cookie_secure.py tests/test_security_fixes.py
```

- **Status:** documented.

## G124 — When a process cache is invalidated from inside a write transaction

- **Rule:** Invalidate immediately **and again after commit**
  (`app.database.after_commit(db, callback)`), and guard the refill with a
  generation counter: capture it before the read, store the snapshot only if
  it is unchanged afterwards. `app/services/trash.py` and `app/features.py`
  are the two implementations to copy.
- **Why:** an invalidation before commit does not make the new row visible to
  other connections. A request that refills the cache in that gap stores the
  pre-commit value, and nothing clears it — so a feature an admin just turned
  off keeps serving (a public share link, for one) until the next write or a
  restart. `database._Connection`'s docstring names the race; a new cache that
  only calls `invalidate_cache()` walks straight into it.
- **Evidence:** caught by the codex prep review of `plan-feature-profiles-core`
  (R1) before the code existed; fixed in `3834640` (2026-09-27), whose tests
  refill from a second connection between the write and its commit, and force
  an invalidation mid-refill.
- **Verify:** `python -m pytest tests/test_features.py -q -k "refill or during_refill"`
  and `grep -n "after_commit" app/features.py app/services/trash.py`.
- **Status:** documented. Extends G13 (reset the cache per test) to the write
  side.

## G125 — When a gated or refusing route is opened by `EventSource`

- **Rule:** never answer an `EventSource` request with an ordinary 4xx body.
  Return **200**, `text/event-stream`, and one `data: {"type":"error",
  "message":…}` frame — every stream consumer in `static/js/` already renders
  that. `features._refusal` branches on `Accept: text/event-stream` first for
  this reason.
- **Ask `auth.is_stream_request(request)`, not the header alone**, wherever the
  refused request may be something else than a stream: Auth, the role gates and
  the limiter do. It wants the header, a GET, and a path under `/api/` that is
  not `/api/v1`. The header alone would turn a refused *write*, or a refused API
  client, into a 200. Three older checks were left on their own header test:
  `features._refusal`, `auth.require_self` and the page-owner check in
  `AuthMiddleware` (which asks for a GET). Do not copy it from them.
- **A foreign stream request may read 200 too:** signed out or over the limit,
  Auth and the limiter answer before the CSRF check. It is refused all the same.
- **Why:** the browser exposes neither the status nor the body of a failed
  stream to page code; only `onerror` fires, and every consumer's `onerror`
  says "Connection lost". A refusal with a real reason reads as a network
  fault.
- **Evidence:** codex prep review of `plan-feature-profiles-core` (R2), six
  stream consumers (`components-settings.js`, `server-card.js`,
  `romm-settings.js`); landed in `d3b4d18` (2026-09-27), pinned per stream in
  `tests/test_features_gate*.py` via `assert_sse_error`.
- **Verify:** `grep -rn "assert_sse_error" tests/ | wc -l` (expect ≥ 6).
- **Status:** documented.

## G126 — When new markup reuses a colour class that E2E tests use as a locator

- **Rule:** before giving a new element on a page `text-shelf-success` (or
  another status colour), grep `tests/e2e/` for a bare class locator on it.
  `span.text-shelf-success` is treated as *the* success message by at least
  three tests (`test_settings.py`, `test_lending.py`, `test_item_copies.py`).
  Style the new element another way, or give the old message a `data-testid`
  and move those tests onto it.
- **Why:** Playwright's `expect(locator)` is strict: a second match fails the
  test, and markup hidden with `x-show` is still in the DOM, so a new tab's
  badges collide with a message on another tab. The unit suite cannot see it;
  only the full E2E run does.
- **Evidence:** Settings → Features' "On" badge (`8d63b15`) put 14 more
  `span.text-shelf-success` on `/settings`; three unrelated E2E tests went red
  at the T11 run of `plan-feature-profiles-core` (2026-09-27). Fixed by
  restyling the badge. The same run found the second route in: a new E2E
  test seeded a share link into the session-scoped server DB and left it, so
  the Sharing card's "Copied!" span (also `text-shelf-success`) rendered for
  every later test. **An E2E test that seeds rows must remove them** — the
  `one_share_link` fixture in `tests/e2e/test_features.py` is the shape.
  **Cleaning up through raw `sqlite3.connect` runs with foreign keys OFF**, so
  deleting an `items` row does not cascade and does not refuse: an item that
  gained a primary copy (a write that gives an owned item a `location_id` — a
  CSV `location` cell, the edit form, a bulk Move) leaves an orphan `item_copies` row
  pointing at a deleted item and at the location you delete next. Delete
  `item_copies` for the item first (`tests/e2e/test_csv.py`
  `test_import_card_lists_created_locations`, `4a4925f`, 2026-10-09).
- **Verify:** `grep -rn 'locator("span.text-shelf' tests/e2e/`
- **Status:** documented. **Lint candidate:** refuse bare colour-class
  locators in `tests/e2e/` in `make check-tests`.

## G127 — When an E2E test drives Browse's filter controls, or relies on a filter being restored

- **Rule:** The filter `<select>`s are folded behind **Filters** at every
  width (Type and Sort only at mobile width) and not visible, so
  `select_option` times out: call `keep_filters_open(page)` before the page
  loads. To make Browse run a swap without them, use the grid/list toggle
  (`[data-testid='view-list']` / `view-grid`), which stays visible. And a
  filter that arrived **in the URL** — a link from an item page, a bookmark —
  is not written to `sessionStorage` (`shelf-browse-qs`) until some swap runs:
  `updateUrl()` is called only from the `htmx:afterSwap` listener (G6), never
  on page load. A test of "leave and come back via a bare `/browse`" must run
  a swap after the filtered page loads, or it tests whatever was stored before.
- **Why:** the #117b restore test passed at desktop and timed out at 390 px on
  the Type select; and arriving at `/browse?author_filter=N` by clicking an
  author link left the previous session value in place, so the bare-`/browse`
  return restored an older filter set, not the author.
- **Evidence:** `67748d4` (2026-09-28), `tests/e2e/test_author_filter.py`.
- **Status:** documented. The second half is also a product question — a
  link-arrived filter is not what a later bare `/browse` restores — left for a
  decision rather than changed silently.

## G128 — When adding a guard to a template line a test pins by its literal source

- **Rule:** before editing a template condition, grep `tests/` for the exact
  line (`grep -rn "if item.source == 'romm'" tests/`). Where a test reads the
  template's **source** and asserts that line, add the new condition as an
  inner `{% if %}` and leave the pinned line byte-identical, rather than
  extending it with `and …`.
- **Why:** such tests exist to fix a structural fact (the RomM action is a
  sibling of the item link, not inside it; the script tags are one per line).
  Extending the pinned line changes nothing the test cares about, but it
  reddens the test. The plan says an existing test must pass unmodified, so
  the builder is then stuck between breaking acceptance and editing a pin.
- **Evidence:** `plan-feature-profiles-sweep`, 2026-09-28.
  `tests/test_romm_browse_action.py` pins `{% if item.source == 'romm' %}` in
  `item_card.html`, so the RomM guard nests `feature_on('romm')` inside it
  (`0ba7b93`). `test_romm_full_integration.py:115` and
  `test_komga_full_integration.py:123` pin the `<script>` tag lines in
  `item_detail.html`, so each tag was wrapped with its line unchanged
  (`8c31fef`). The impl plan's guard table had called for the extended form.
  The same holds for `static/js/*.js`: `tests/test_intake.py` pins lines of
  `intake.js`, and a plan that rewrote `confirm()` did not list that file
  (plan review of `photo-isbn-of-another-wish`, 2026-12-26; `ab964d5f`). There the
  pinned line had to change, so the test was updated and still proves its fact.
- **Verify:** `grep -rln "read_text()" tests/ | xargs grep -lE "\.(html|js)"`
  lists the tests that read template or script source.
- **Status:** documented.

## G129 — When a choice's explanation lives only in a `title` attribute

- **Rule:** if the user must see what an option does before choosing it,
  render that as visible text. A `title` may supplement it, never be its
  only surface: a touch screen has no hover, and a `disabled` button may show
  no tooltip at all.
- **Why:** a server-rendered test that finds the copy in the HTML passes
  whether the copy is on the page or in an attribute, and desktop review
  hovers past the gap. Only a touch context makes it deterministic.
- **Evidence:** `feat/feature-profiles-wizard` diff review (codex M1,
  2026-09-29). Setup showed each profile's `Adds:` list; Settings → Features
  put it only in button titles, so at 390×844 the row read "Minimal
  Standard Everything". Fixed by rendering the copy as card text; the pins
  strip tags before asserting and check the block in a touch context.
- **Verify:** `grep -rn 'title="{{' app/templates/` — each hit should carry
  copy that is also visible, or copy nobody needs before acting.
- **Status:** documented. Lint candidate in principle, but "needed before
  choosing" is a judgement.

## G130 — When a test seeds a `upc` and then scans or looks it up

- **Rule:** seed `upc=upc_svc.normalize_upc(code)` (`app/services/upc.py`),
  never the raw 12-digit UPC-A, whenever the test then finds the item by
  barcode — `/api/scan` in any mode, or a dupe check. A raw seed is fine only
  where nothing matches on it.
- **Why:** `items.upc` is stored as EAN-13, and the scan path normalizes the
  scanned code before it looks. A 12-digit seed is a row no scan can reach,
  so the test sees *not found* instead of the item, and the failure reads as
  a routing or mode bug rather than a fixture one.
- **Evidence:** `feat/watched-played` T2 (`0509e1e`, 2026-09-29): the Quick
  Rate verb case seeded a DVD and a game by raw UPC, and two of three
  parametrised cases returned `not_owned`. Fixed by normalizing the seed, the
  pattern `tests/test_scan_upc_enrichment.py` already used.
- **Verify:** `grep -rn 'upc="[0-9]\{12\}"' tests/` — each hit should be a
  test that never scans or dedupes on that code.
- **Status:** documented. Not a lint candidate: a raw seed is legitimate where
  nothing matches on it.


## G131 — When parsing a foreign export's free-text cell into a structured value

- **Rule:** decide by a rule the file's own **content** cannot satisfy by
  accident, and when normalizing a messy value, **strip an allowlist** of
  known decorations and refuse whatever is left — never strip everything that
  is not the target shape. Test the rule against the export's *real* column
  names and cell text, not tidy fixtures.
- **Why:** two instances in one importer, both built exactly as specified and
  both green on the fixtures the spec implied:
  - **Delimiter from the header.** "Tab when the header has a tab and no comma
    outside quotes" reads LibraryThing's classic TSV as CSV, because one of its
    column *names* is `Author (First, Last)`, unquoted. Every row then parses
    into one garbage column. Now: tab when unquoted tabs outnumber unquoted
    commas (`dd9eae5`).
  - **Price from a cell.** `re.sub(r"[^0-9,.\-]", "", value)` turns
    `£5 (2 for 1)` into `521` and `1e400` into `1400` — a convincing wrong
    number, written to the user's copy with no error. Now: remove currency
    symbols (Unicode `Sc`), whitespace and a three-letter code, then require
    a plain number (`1f210ee`).
- **Evidence:** `feat/imports-lt-libib`, 2026-09-29. The delimiter case was
  found by the T2 subagent writing a TSV fixture with the real header; the
  price case by the T6 pin sweeping values the `CHECK` would refuse.
- **Verify:** `python -m pytest tests/test_catalogue_imports.py -q -k
  "delimiter or price"` — both halves have parametrised pins.
- **Status:** documented. Not a lint candidate — whether a stripped character
  was decoration is a judgement about the source format.

## G132 — When a plan adds a new page, a cover grid or a vendored file

- **Rule:** put the three structural unit tests in the touch-set of the task
  that adds the thing, as G80 does for the badge:
  - a new top-level `GET` page → `tests/test_nav.py`
    (`test_every_top_level_page_is_reachable_from_the_nav`) needs a `NAV_TABS`
    entry **or** an `EXEMPT` reason naming the link that reaches it;
  - any element forced into a box (`aspect-[…]` or `aspect-N/M`,
    `object-cover`, `.cover-card`) → `tests/test_cover_shape_guard.py` needs
    `data-cover-shape="{{ cover_shape(media_type) }}"` on it, so the query
    feeding it must select `media_type`;
  - a vendored asset → `tests/test_vendor_integrity.py` hashes only the
    **top level** of `static/vendor/` (`iterdir()`), so a file goes flat there
    with its `HASHES` line. A subfolder, or `static/fonts/`, is not checked.
- **A print view or any other second page counts.** `feat/copy-labels`
  (2026-10-19) planned `GET /labels` as a nav tab and stated "no `EXEMPT` row
  needed" — true for that page and silent on its sibling `GET /labels/sheet`,
  which went red and took an `EXEMPT` reason in T7 (`a0f2198`). Enumerate
  every new unparameterised `GET`, not just the one the nav links.
- **A new `NAV_TABS` entry also needs a line in `static/js/page-launcher.js`.**
  The launcher keeps its own `allowed` map of every nav path, and
  `tests/test_page_launcher.py::test_launcher_is_request_storage_and_interpreter_free`
  pins one `shelfUrl('<path>')` per tab. `feat/gift-wishlists` T5 (2026-12-07)
  added the `gifts` tab without it and the gate went red (fixed in `8266c728`).
- **Why:** each test fails with a clear message, but only when `make test`
  runs. A plan that leaves the file out of the touch-set leaves the builder a
  red gate on a file it was not given, as with G80.
- **Evidence:** `feat/wrapups`, 2026-09-30. The impl plan caught the vendor
  rule and missed the other two. `1ae8687` added the `EXEMPT` reason for
  `/stats/wrapup` and `media_type` on the tiles.
- **Verify:**

```bash
grep -n "EXEMPT = {" tests/test_nav.py
grep -n "def test_every_forced_cover_box_declares_its_shape" tests/test_cover_shape_guard.py
grep -n "iterdir" tests/test_vendor_integrity.py
```

- **Status:** documented. The tests are the lint. This entry exists so
  `/impl-plan` names the files.

## G133 — When a test confirms two periodical issues with the same barcode

- **Rule:** give each `POST /api/periodicals/confirm` in one test its own
  **EAN and supplement pair**. Keeping the EAN and changing the two-digit
  supplement is enough (`BARCODE[:13] + "07"`). A distinct `issue_number`,
  `issue_date` or `publication_issn` does **not** make the second POST a new
  issue.
- **Why:** `find_duplicate_issue` tries the barcode strategy first
  (`barcode_ean` + `barcode_supplement`), and that strategy does not filter by
  `publication_id`. That is deliberate: one printed barcode is one physical
  issue, even after the user corrects the ISSN. So the second POST returns
  the `duplicate` card of the **first** item, writes no publication, and never links a new
  issue — and a test asserting on the second issue reads state the route
  never reached.
- **Evidence:** `feat/issue-138-periodical-issn-identity`, 2026-09-30
  (`b108bfa`). The impl plan specified distinct issue numbers only, and the
  builder caught the redirect before writing the assertion. The same path
  hid a real defect until `b723bea`: the route wrote the publication *before*
  the duplicate check, so the redirect left an empty publication behind.
- **Verify:**

```bash
grep -n "WHERE pi.barcode_ean = ? AND pi.barcode_supplement = ?" app/services/periodical_records.py
```

- **Status:** documented. Retire it if the barcode strategy becomes scoped
  to a publication.

## G134 — When a test drives code that reads or writes a file under `DATA_DIR` through a module-level path

- **Rule:** a module-level constant *derived* from `DATA_DIR`
  (`CACHE_FILE = DATA_DIR / ".isbn_price_cache.json"` in
  `app/services/isbndb.py`) escapes the test isolation. Patch the module's
  load/save helpers in the test (`isbndb._load_cache` / `_save_cache`, as
  `tests/test_valuation_report.py` does), or — in new code — resolve the path
  at call time from `app.config.DATA_DIR`, as `import_staging._staging_dir()`
  does.
- **Why:** `tests/conftest.py::_redirect_stale_path_constants` redirects only
  attributes *named* `DATA_DIR`, `DATABASE_PATH` or `COVERS_DIR`. A path
  computed from `DATA_DIR` at import time has another name and keeps the real
  directory, so an unpatched test writes into the repo's `data/` (or `/data`
  in the container) and passes. Nothing fails; the pollution is silent.
- **Evidence:** `3fd1a78` / `0137126` (2026-09-30, price-alerts T3/T4). The
  price-alert pass loads and saves the ISBNdb cache itself; every `run_pass`
  and `check_price_alerts` test patches both helpers for this reason.
- **Verify:** lists every module-level path built from `DATA_DIR` outside
  `app/config.py` (whose two are redirected by name); each hit is one
  conftest does not redirect.

```bash
grep -rnE '^[A-Z_]+ *= *DATA_DIR */' app --include=*.py | grep -v '^app/config.py'
```

- **Status:** documented. Retire it when `isbndb.CACHE_FILE` resolves at call
  time and the grep above returns nothing.

## G135 — When a plan adds a feature-registry entry that should not start on for every install

- **Rule:** a new `Feature` reads as **on** on every upgraded install until
  something writes its `feature.<key>` row — whatever profile that install
  applied. If the feature should start off for some installs, append a data
  migration that writes the row (`INSERT OR IGNORE`, so a choice already made
  stands), keyed on a flag the install already has.
- **Why:** `features._flags()` is `get_setting(...) != "0"`, so a missing row
  is on. `apply_profile` writes rows only for the features that existed when
  the profile was applied. An install that applied Standard before the
  feature existed therefore gets an Everything-only feature switched on by the
  upgrade, and a feature that spends a paid key (ISBNdb) starts spending it.
- **Evidence:** price-alerts test drive, Observation 5 (2026-10-01): the prod
  copy had no feature rows and the new row read On. Fixed by migration 41
  (`a2d9b54`), which starts `price_alerts` off where `feature.valuation` is
  `'0'`.
- **Verify:**

```bash
grep -n "get_setting(db, setting_key(k)) != \"0\"" app/features.py
```

- **Status:** documented. Retire it if an absent flag row ever resolves
  through the install's profile instead of reading as on.

## G136 — When an Alpine method switches a settings tab and then touches an element on the new tab

- **Rule:** do not scroll to or focus an element on the newly shown panel at
  `$nextTick`. Wait until the element is actually visible (`offsetParent`
  non-null), checking frame by frame with a bounded retry, as
  `settingsTabs.goToField()` does.
- **Why:** under this Alpine CSP build the panel's `x-show` has not applied by
  the time `$nextTick` runs — measured: hidden at `$nextTick`, hidden at
  `setTimeout(0)`, visible one `requestAnimationFrame` after `$nextTick`.
  `scrollIntoView()` and `focus()` on a hidden element silently do nothing, so
  the method looks correct, raises nothing, and the page guard stays clean.
- **Evidence:** price-alerts test drive, Observation 4 (`18be8b3`,
  2026-10-01). The first fix used `$nextTick` alone; the new E2E test
  (`test_notify_link_lands_on_the_notify_field`) failed in both modes with
  "viewport ratio 0" until the frame wait went in.
- **Verify:**

```bash
grep -n "offsetParent" static/js/components-settings.js
```

- **Status:** documented.

## G137 — When a client caches an external service's answer

- **Rule:** cache an **answer**, never a failure. Write the entry only for a
  response that says something about the thing looked up (a 200, or a 404
  that means "no such record"). A 401/403, 429, 5xx or timeout must leave any
  existing entry untouched.
- **Why:** the ISBNdb price cache is trusted for 365 days. Caching `None` for
  a refused or rate-limited request overwrote good prices, and the valuation
  report then showed no price for those books for a year without asking
  again. The nightly price-alert pass made it recur unattended.
- **Evidence:** price-alerts test drive, Observation 1 (2026-10-01): a stub
  429 replaced a cached $20.00 with `None`, and valuation's next read returned
  `None` with zero requests. Fixed in `a8336de`
  (`isbndb._CACHEABLE_STATUSES`).
- **Verify:**

```bash
grep -n "_CACHEABLE_STATUSES" app/services/isbndb.py
```

- **Status:** documented. The rule applies to any new cached lookup.

## G138 — When a response header echoes the request's path (`Refresh`, `Location`, a future `next=`)

- **Rule:** build the target from `request.scope["raw_path"]` and
  `scope["query_string"]`, decoded `latin-1`, never from `request.url.path`.
  Then collapse any leading run of `/` and `\` to one `/`
  (`"/" + raw.lstrip("/\\")`). Pin both by equality.
- **Why:** `request.url.path` is percent-**decoded**, so
  `/browse%0d%0aX-Injected:1` becomes a path holding CR LF, ready to split a
  header. And ASGI delivers `GET //evil.example/x` as path `//evil.example/x`,
  which a browser reads as protocol-relative: an open redirect. `/\host` and
  `///host` are the same trap; a `[1:]` slice misses them.
- **Evidence:** issue #149, `5d42f45` (2026-10-08) — `_cross_site_bounce` in
  `app/main.py`. Starlette's TestClient sends both shapes verbatim, so
  `tests/test_auth_cross_site_arrival.py` pins them as plain unit tests.
  Swapping the `lstrip` for the raw path turns 3 of them red.
- **Verify:**

```bash
grep -n 'raw_path\|lstrip("/' app/main.py
```

- **Status:** documented. The design plan names a `next=` redirect after login
  as the revisit; it is this rule's next caller.

## G139 — When a test needs a request to be cross-site

- **Rule:** use a different **host**, not a different port. Serve the other
  site from `127.0.0.1` and address Shelf as `localhost` (or the reverse).
  Prove it was cross-site by asserting on something only the cross-site leg
  produces — for the auth bounce, a 200 carrying a `refresh` header.
- **Why:** a site is scheme plus registrable domain; the port does not count.
  `127.0.0.1:A` linking to `127.0.0.1:B` is same-site, so `SameSite=Strict`
  cookies are sent and the test passes for the wrong reason. The E2E
  `upc_stub` is exactly that shape. Chromium reaches the `127.0.0.1`-bound E2E
  uvicorn as `localhost` with no bind change.
- **Evidence:** issue #149 probe (`probe_strict_arrival.out`) and
  `tests/e2e/test_auth_arrival.py` (2026-10-08). With the bounce disabled,
  the logged-in test lands on `/login`.
- **Verify:**

```bash
grep -n '127.0.0.1\|localhost' tests/e2e/test_auth_arrival.py
```

- **Status:** documented.

## G140 — When a plan, prompt or test names a media type by its stored value

- **Rule:** read `app.config.MEDIA_TYPES` before you write a type value.
  There is **no `music` type**. The music formats are `vinyl`, `cassette`,
  `cd` and `digital_music`. For "a type with no reading status", use one of
  those or `magazine` (`STATUS_MEDIA_TYPES` is the book family plus `dvd` and
  `video_game`).
- **Why:** user docs say "music" and so does the item page's prose, so
  "music" reads like a value. It is not one. `insert_item(media_type="music")`
  raises `UnknownMediaType`, so a test meant to prove "no status for this
  type" goes red for an unrelated reason. A `select_option("#media-type",
  "music")` in E2E times out.
- **Evidence:** plan `issue-148-scan-default-status` (2026-10-09). The design
  and the impl plan both named `music` as the non-status type in T1, T2, T4
  and T5. T1's first test run failed on it, and the later prompts were
  corrected to `vinyl`.
- **Verify:**

```bash
python3 -c "from app.config import MEDIA_TYPES, STATUS_MEDIA_TYPES as S; print([t for t in MEDIA_TYPES if t not in S])"
```

- **Status:** documented. This is a lint candidate: grep plan docs and tests
  for `media_type="music"` / `"music"` as a value.

## G141 — When an E2E test asserts "no call to provider X" through the shared stub

- **Rule:** filter `upc_stub["requests"]` by path (`/lookup` is UPC Item DB),
  and never assert on the total length of the list. To prove a request went to
  the second provider, assert that its own path is present. A call to an outside
  host is refused and recorded in `upc_stub["refused"]`, never here (G292).
- **Why:** one stdlib stub fronts more than one provider. `_UpcStubHandler`
  appends **every** GET before it dispatches, and since
  `scan-977-periodicals` every E2E server also points `SHELF_ISSN_PORTAL_URL`
  at it (the stub answers 404, which the client reads as `no_match`). A correct
  ISSN request therefore makes the list longer. An "unchanged length" check
  fails on exactly the behaviour it was meant to prove.
- **Evidence:** plan-review Codex R2, `scan-977-periodicals`, 2026-10-15. The
  plan asked for a length check. `tests/e2e/test_features.py::test_a_977_scan_from_scan_with_every_feature_off`
  filters by path instead (`a632598`).
- **Verify:**

```bash
grep -rn 'len(upc_stub\["requests"\])' tests/e2e
# every hit is used only as a slice offset, never compared before and after.
```

- **Status:** documented. Revisit when the stub gains a third provider, or
  when it is split into one stub per provider.

## G142 — When a class's spelling changes (a Tailwind upgrade, a rename sweep, a canonicalising tool)

- **Rule:** before keeping the new spelling, grep `tests/` and `scripts/` for
  the **old** one, and read every hit. Three kinds of check go blind without
  failing:
  - a **negative pin** (`assert '… aspect-[2/3] …' not in html`) now passes
    whatever the page renders;
  - a **regex guard** keyed on the spelling (`aspect-\[`) stops seeing the
    sites it exists to police;
  - an **exemption reason** that cites a class's behaviour (`h-22 is not a
    built class`) becomes false when the build starts compiling it.
  A positive pin goes red and gets fixed; these three stay green, which is the
  trap. Pair a negative pin with a positive one on the same element.
- **Why:** the Tailwind 4 upgrade tool canonicalised more than its documented
  rename table (`aspect-[2/3]` → `aspect-2/3`, `max-h-[28rem]` → `max-h-112`,
  `has-[:checked]:` → `has-checked:`, `break-words` → `wrap-break-word`), and
  v4 compiles any integer spacing step, so v3's dead `h-22` went live.
  `make test` was green throughout.
- **Evidence:** `feat/issue-160-tailwind-4`, 2026-10-16. `4ab4b49` widened
  `test_cover_shape_guard.py`'s `_BOX` to `aspect-(?:\[|\d)` and re-aimed the
  negative pin at `test_wrapup_route.py:164`. `46eae6c` dropped `h-22` from
  `scan.html:64` and rewrote that file's exemption reason.
- **Verify:**

```bash
grep -n '_BOX = re.compile' tests/test_cover_shape_guard.py   # matches aspect-N/M too
grep -rn "aspect-\[2/3\]" app/templates static/js           # empty: no old spelling left
```

- **Status:** documented. The negative-pin half is a lint candidate: flag a
  `not in html` assertion on a class string with no positive assertion
  on the same element.

## G143 — When cover-candidate metadata must survive after the user picks the image

- **Rule:** Trace the value through the shared candidate template, **both**
  cover-selection writers (`items_covers.cover_select` and
  `cover_review_actions.cover_review_select`), the download-with-provenance
  path (`items_common.py`, `edition["edition_isbn"]`) and portable-archive
  export/import. Write metadata that describes a cover only in the statement
  that installs or replaces that same cover. A kept local cover keeps its own
  metadata.
- **Why:** the picker has one fragment (`fragments/cover_search.html`) but two
  independent POST endpoints, and the portable archive moves cover bytes
  through a third writer. A candidate-level test can pass while one endpoint
  drops the form fields, or while export/import keeps the image and silently
  clears the metadata that explains it. That is live today: the archive's
  export whitelist (`_ITEM_COLUMNS`, `app/services/archive_format.py`) omits
  `cover_edition_isbn`/`cover_edition_language`, and all three import paths
  (`_apply_restore`, `_apply_update`, `_apply_create` in
  `app/services/archive_apply.py`) NULL them through `covers.set_item_cover`,
  which `_land` calls for each.
- **Evidence:** plan `cover-editions` review (codex R1/R2, 2026-10-18).
  `b615cfc` added the review-queue pin
  (`test_picking_a_librarything_tile_stores_provenance_and_advances`). The
  archive gap was deferred, not fixed (`app/services/archive_format.py:53-68`).
  Since `archive-record-savepoint` (`e07eeb8f`) the three import paths decide
  their cover inside the record and hand a cover step back; the one
  `covers.set_item_cover` call that writes it is in `archive_apply._land`,
  after the record's savepoint is released.
- **Verify:**

```bash
grep -n "edition_isbn\|edition_language" app/routers/items_covers.py app/routers/cover_review_actions.py app/routers/items_common.py
grep -n "cover_edition_isbn\|cover_edition_language" app/services/archive_*.py   # no hits = archive gap still open
```

- **Status:** documented; the archive half is an open follow-up ("portable
  archive should carry cover provenance"). Not a lint candidate.

## G144 — When a UI-backed selection is capped and the route accepts an offset

- **Rule:** a nonzero offset must be reachable from the rendered page. Fetch
  one row past the cap to derive `has_next`, render Previous/Next links that
  keep the active selector, and test by **following the rendered link**, not by
  requesting the offset URL directly. Also pin that exactly `cap` rows shows no
  Next.
- **Why:** an `offset` parameter plus a direct-URL test proves only that a
  hidden backend path works. If every link into the page omits the offset, the
  rows past the cap silently never print or export, and the suite stays green.
- **Evidence:** `plan-copy-labels` codex plan review R2 (2026-10-19): the label
  sheet capped at 300 and its planned test requested `offset=300` directly,
  while every entry link (the Assign result, the Print form, the item page)
  reached offset 0. Fixed before the build in T7 (`a0f2198`):
  `tests/test_labels_page.py::TestContinuation` walks 301 labels by their Next
  and Previous links.
- **Verify:**

```bash
python -m pytest tests/test_labels_page.py -q -k Continuation
```

- **Status:** documented. Not a lint candidate — whether a page's cap is
  reachable is a property of its links, not its route.

## G145 — When an HTMX action's refusal must be seen

- **Rule:** htmx never swaps a 4xx body. A refusal the user can correct
  answers **200** with the fragment carrying an inline error; a refusal that
  keeps its 4xx (not found, gone) sets `HX-Trigger` with a toast —
  `item_copies._refusal` or `items_common._toast_header(message, "error")` —
  and its body is never claimed to render. Pin the visible channel in the
  route test: the inline error in a 200 body, or the exact `HX-Trigger` header
  on the 4xx. A test asserting a 4xx body's text passes over an invisible
  refusal. A refusal made **outside `AuthMiddleware`** (RateLimit's 429,
  BodyLimit's 413) cannot know the user's language, so it sends no text: an
  empty body and `HX-Trigger: {"shelfRefused": {"target": "body", "kind": …}}`,
  which `static/js/app.js` words from the page's own catalog. Keep the fixed
  `"target": "body"`: htmx dispatches `HX-Trigger` on the control that sent
  the request, and a swap that removed it meanwhile swallows the event.
  **One exception:** the limiter words the error frame of a *stream* itself
  (G125), in the language of `Accept-Language`, because an `EventSource` cannot
  read a header. The saved language stays unread there.
  Auth's 403 for `/api` and htmx (no library, a refused proxy sign-in) sends the
  same event with kind `access` and **keeps its text**, which other clients
  read. A plain `fetch` never reads `HX-Trigger`: `app.js` wraps `window.fetch`
  and raises `shelfRefused` from a 403 that carries it, and from no other status.
  A 4xx or 5xx **without** any `HX-*` header that answers a click, a submit or a
  changed control is worded by `app.js`: with the body, if that is a short sentence
  and not a 403, else with a general one. On a GET a change counts when the changed
  control sent the request itself (every Browse filter), and then a lost reply is
  said too (`sentByAPress`). Still send the header where the sentence
  matters, and for a request that no press started: those stay silent.
- **Why:** htmx's default `responseHandling` maps `[45]..` to `swap: false`.
  The fragment is correct, the test reading it is green, and the user sees a
  click that did nothing. `HX-Trigger` is read before that rule is consulted,
  so the toast fires on a refusal; `HX-Trigger-After-Swap` would not, since no
  swap happens.
- **Evidence:** codex plan review of `audit-sessions` (R5, 2026-10-20): the
  plan specified 400/404 refusal fragments for the audit start, notes and
  report actions; rev 2 moved them to 200-inline / 404-toast, pinned in
  `tests/test_audits_routes.py` and `tests/test_audits_actions.py`. The rule
  was already stated in `app/routers/item_copies.py`'s `_refusal` docstring,
  where a plan author cannot be expected to find it.
  `shelfRefused` and its `target`: plan `request-edge-limits` review codex-R1
  (`070ae617`, `efa1580c`, 2026-12-10). Kind `access` and the `fetch` wrapper:
  `defect-sweep-2026-12l` (2026-12-24), pinned by `tests/e2e/test_access_lost.py`.
- **Verify:** both find nothing. Every `beforeSwap` listener only *refuses* a
  swap (Shelf Fill, Home's Update dialog (G241), the scan guard in `app.js`), so
  the default still applies to a 4xx —

```bash
grep -rnE "shouldSwap *= *true" static/js/ app/templates/ | grep -v vendor
grep -rn "responseHandling" static/js/ app/templates/ | grep -v vendor
```

- **Status:** the silent press is pinned by `tests/e2e/test_refused_presses.py`; the rest
  is documented. Lint candidate, weakly: an `HTMLResponse(...,
  status_code=4xx)` in a router with no `HX-Trigger` beside it.

## G146 — When a NULL foreign key would carry domain meaning

- **Rule:** never let `NULL` in a column with `ON DELETE SET NULL` also mean
  something — "whole library", "item-level", "unassigned on purpose". Store the
  meaning in its own column (a `scope`, a `copy_specific` flag, a name
  snapshot) and read it from there; the FK says only which row, while it lasts.
- **Why:** deleting the referenced row turns the record into the special
  case. An audit of a deleted location read as a whole-library audit and
  offered to mark the entire catalogue missing; an entry naming a purged copy
  read as item-level and confirmed every sibling. Nothing errors — the history
  silently changes meaning.
- **Evidence:** codex plan review of `audit-sessions` (R1, R3, 2026-10-20);
  fixed in the schema before any code (`d1d691d`): `audit_sessions.scope` +
  `location_name`, `audit_entries.copy_specific`. Pinned by
  `tests/test_audits_service.py::TestDeletedLocation` and `TestPurgedCopy`.
- **Verify:** every scope decision reads the column, not the NULL —

```bash
grep -n "location_id is None\|location_id IS NULL" app/services/audits.py
python -m pytest tests/test_audits_service.py -q -k "Deleted or Purged"
```

  The first grep's hits must each be a parameter only a `scope` check passes
  (`expected_rows(db, None)` is reached only for `scope = 'library'`).
- **Status:** documented. Not a lint candidate — which NULLs mean something is
  a design property.

## G147 — When adding user-owned state in a relationship table

- **Rule:** decide the portable archive's contract for it explicitly, and say
  it in `docs/upgrading-and-backups.md` either way. `build_archive`'s payload
  (`app/services/archive_export.py`) and `_LIBRARY_KEYS`
  (`app/services/archive_format.py`) are a closed list; a table
  not named there is silently not carried. A full database backup carrying the
  table (`VACUUM INTO`) is not evidence that the archive does. Carrying a pair
  needs both endpoints mapped to destination ids — the import's `id_map` covers
  only created items — so it is a design, not an extra loop.
- **Why:** schema parity, legacy-upgrade, fresh-bootstrap and backup tests all
  pass while a move to a new server resets the user's decisions. Today
  `item_links`, `list_items`, audit history and `duplicate_dismissals` are all
  outside the archive; the one follow-up that carries them should be designed
  once for all of them.
- **Evidence:** codex plan review of `duplicate-audit` (R1, 2026-10-21).
  Deferred; `docs/upgrading-and-backups.md` names the gap (`63ad3bb`).
- **Verify:** `grep -n "_LIBRARY_KEYS" -A4 app/services/archive_format.py`, and every
  relationship table it lacks is named as not carried in
  `docs/upgrading-and-backups.md`'s portable-archive section.
- **Status:** documented.

## G148 — When a mutating `fetch()` takes its method from a variable

- **Rule:** spell the method as a string literal inside each `fetch()` call —
  `method: 'POST'`, not `method: method` or a shared `send(method, …)` helper.
  Write one small wrapper per method (`postJson`, `deleteJson`), each with its
  own `X-CSRF-Token` header.
- **Why:** `scripts/check_csrf_fetch.py` finds a mutating call by matching a
  literal `method: 'POST|PUT|PATCH|DELETE'` near the `fetch(`. A computed
  method reads as a GET, so the lint passes with the header removed, and the
  route answers a bare 403 in production.
- **Evidence:** plan `duplicate-audit` T5 (`0445f81`, 2026-10-21): the first
  `duplicates.js` used one `send(method, …)` helper; deleting its header left
  `make check-csrf` green. Split into `postJson`/`deleteJson`, the same deletion
  fails the lint.
- **Verify:** `grep -n "_MUTATING" scripts/check_csrf_fetch.py` still matches
  only a quoted method.
- **Status:** documented. **Lint candidate:** make `check_csrf_fetch.py` flag a
  `fetch()` whose `method:` value is not a string literal.

## G149 — When a test deletes a parent row through its own `sqlite3.connect`

- **Rule:** a raw `sqlite3.connect(...)` has `PRAGMA foreign_keys` **off**, so
  `ON DELETE CASCADE` and `ON DELETE SET NULL` do not fire on it. Only
  `get_db()` turns the pragma on, per connection. A test or E2E cleanup helper
  that deletes a parent row on its own connection must delete the children
  first (or run `PRAGMA foreign_keys=ON` on that connection), and a test that
  wants to *prove* a cascade must delete through `get_db()` — the `db` fixture.
- **Why:** with the pragma off the delete succeeds and leaves orphan child
  rows behind. On the session-scoped `live_server` (G34) those orphans are
  read by every later file, and a cascade test written on a raw connection
  passes on the orphan check only if it never looks at the children.
- **Evidence:** `feat/release-radar` T10 (`5ed088e`, 2026-10-22): the E2E
  cleanup deletes `release_watches` rows through `tests/e2e`'s raw
  connections, so it deletes `upcoming_releases` explicitly rather than
  relying on the `watch_id` cascade. The unit cascade tests
  (`tests/test_release_radar_migration.py`, `tests/test_release_watch_routes.py`)
  go through `db`/the app, where the pragma is on.
- **Verify:** `grep -n "foreign_keys=ON" app/database.py` still shows the
  pragma inside `get_db()`, and `grep -rn "sqlite3.connect" tests/e2e/ | head`
  still finds the raw helpers.
- **Status:** documented.

## G150 — When a route must answer `HEAD`

- **Rule:** register it with `@router.api_route(path, methods=["GET", "HEAD"])`.
  FastAPI's `@router.get` serves `GET` only, so a `HEAD` gets **405**.
- **Why:** Starlette's plain `Route` adds `HEAD` to a `GET` route, and FastAPI's
  `APIRoute` does not. A monitor's or uptime checker's `HEAD` probe on a
  `@router.get` route fails while a browser or curl `GET` works.
- **Evidence:** plan `homelab-citizen` triage (claude R1 / codex R3, measured on
  `HEAD /health` → 405); `GET /api/v1/stats` registered for both in T5
  (`a15a8a5`, 2026-10-27). `tests/test_features.py::_route_census` skips
  `HEAD`, so the registry lints are unaffected.
- **Verify:** `python -m pytest tests/test_api_v1_stats.py -k head -q` passes,
  and `grep -rn "methods=\[\"GET\", \"HEAD\"\]" app/routers/` finds the route.
- **Also — the schema:** a `GET`+`HEAD` `api_route` becomes two OpenAPI
  operations with **one** `operationId`, and `get_openapi` warns
  `Duplicate Operation ID`. Client generators refuse the duplicate. A schema
  that publishes such routes drops the `head` operations (HEAD is implicit for
  every GET), as `api_v1._schema()` does; `tests/test_api_v1_openapi.py`
  pins unique ids (`api-v1-surface` T7, `48b603c1`, 2026-11-29).
- **Status:** documented.

## G151 — When a test needs the live instance of a middleware

- **Rule:** `app.middleware_stack` is `None` until the first request. Build it
  once **and assign it** — `if app.middleware_stack is None:
  app.middleware_stack = app.build_middleware_stack()` — then walk `.app` with
  `isinstance`. Never call `build_middleware_stack()` and walk the result
  without assigning it.
- **Why:** each `build_middleware_stack()` call returns a **new** chain with
  new middleware instances. State cleared on an unassigned copy (a rate
  limiter's `_hits`) is not the state the app serves from, so the test
  passes or fails depending on test order.
- **Evidence:** plan `homelab-citizen` triage (claude R2 / codex R4, measured);
  `tests/test_api_v1_rate_limit.py::_limiter` (`4e5f780`, 2026-10-27).
- **Verify:** `grep -n "app.middleware_stack = app.build_middleware_stack()"
  tests/test_api_v1_rate_limit.py` still matches.
- **Status:** documented.

## G152 — When two layers each parse the same credential header

- **Rule:** parse it in one helper that both call. The rate limiter's
  per-token bucket and the auth branch both read `Authorization` through
  `api_tokens.parse_bearer` (scheme `casefold`, credential `strip`), and the
  bucket key is a hash of the **parsed credential**, never of the raw header.
- **Why:** auth accepts `Bearer x`, `bearer x` and `Bearer   x` as one token;
  a limiter keyed on the raw header gives each spelling a fresh bucket, so one
  token can multiply its rate limit by respelling the header.
- **Evidence:** plan `homelab-citizen` triage (codex R1); fixed in T3/T6
  (`e4db74e`, `4e5f780`, 2026-10-27).
  `tests/test_api_v1_rate_limit.py::test_spellings_of_one_token_share_one_bucket`
  goes red against a raw-header key.
- **Verify:** `grep -n "parse_bearer" app/main.py` shows both the auth branch
  and `RateLimitMiddleware._token_key`.
- **Status:** documented.

## G153 — When a hot read path "touches" a timestamp with a guarded UPDATE

- **Rule:** select whether the touch is due first (a computed column on the
  read you already make), and run the `UPDATE` only when it is. Keep the
  guard in the `UPDATE`'s `WHERE` as the race re-check. A guard in the `WHERE`
  alone is not enough.
- **Why:** on this Python/SQLite stack a zero-row `UPDATE` still opens a write
  transaction and takes the writer lock until commit, and under another open
  writer it waits the 5 s default timeout and raises. A dashboard polling
  every few seconds would contend for the lock on every request and could 500
  during a long write, even though no row changes.
- **Evidence:** plan `homelab-citizen` triage (codex R2, measured: rowcount 0,
  `in_transaction True`, a second `BEGIN IMMEDIATE` → `database is locked`).
  `api_tokens.resolve` selects `touch_due` (`e4db74e`, 2026-10-27); a
  statement-spy test pins that no `UPDATE` runs inside the window.
- **Verify:** `python -m pytest tests/test_api_tokens_service.py -k "no_update" -q`
  passes.
- **Status:** documented.

## G154 — When a UI string is translated outside a request

- **Rule:** call `i18n.gettext()` where the string is rendered or returned, 
  never at module level. A registry that stores display text (`NAV_TABS`, 
  label dicts) keeps the English wrapped in `N_()` and the template translates 
  it: `{{ _(tab.label) }}`. In a router, call `i18n.gettext(...)` by its full 
  name; don't import it as `_`.
- **Why:** the locale is a per-request contextvar (`app/i18n.py`). 
  A module-level `gettext("Browse")` runs at import, before any request, and 
  freezes to English for every user. A `_` alias breaks differently: most 
  routes take `_=Depends(require_role(...))`, so inside those functions 
  `_("...")` calls the dependency's return value.
- **Evidence:** caught while building the first translation catalog, 2026-10-20 
  (`auth_routes.change_own_password` takes `_=Depends`).
- **Verify:**

```bash
grep -rnE "^[A-Z_]+ *= *.*\bgettext\(" app/          # module-level translation: expect no hits
grep -rn "import gettext as _" app/routers/            # expect no hits
```

- **Status:** documented. `make check-i18n` catches unextracted strings, and
  most unmarked text in templates, script messages and the common Python shapes
  (toasts, refusals, `message` keys, shown errors), but not import-time
  translation, nor a Python text in a tuple or built with `+=`.
- **Also:** do not translate a text that code compares. The service returns the
  English, wrapped in `N_()`, and the route translates it after the comparison.
  Evidence: the Hardcover export counts a book as "not found" by the message
  `services/hardcover.py` returns; translated there, every such book counted as an
  error in German (`tests/test_messages_providers.py`).
- **Also:** `i18n.gettext(message)` and `i18n.ngettext(singular, plural, n)`
  take **no format keywords**. Unlike Jinja's `_('… %(x)s', x=…)`, a router
  interpolates after translating: `i18n.gettext("Filled %(count)s") % {"count": n}`.
  A plan that writes the Jinja form in Python is a `TypeError` on first call.
  Evidence: `audnexus-provider` T7's plan specified the kwarg form; caught at
  drafting, `fc096dd`, 2026-11-13.
- **Also:** never pass `gettext()` a subscript. The extractor reads
  `gettext(row["label"])` as the string "label" and adds it to every catalog.
  Put the value in a local variable first. Evidence: `2e1c76fd`, 2026-12-20.
- **Also:** text for somebody other than the person of the request (a
  notification) must name its locale: write it as a function in
  `app/services/notify_text.py`, or wrap it in `i18n.speaking(locale)`. A
  background task runs in a copy of the actor's context, so a bare `gettext`
  there answers in the actor's language (`tests/test_notify_language.py`).

## G155 — When the Audiobookshelf sync gains a field in its `desired` dict

- **Rule:** add the column to **both** `SELECT`s the update arm can compare
  against in `app/services/audiobookshelf.py::sync` — the `abs_id` match
  (physical `items`) and the ISBN adopt (`items_live`) — not only the one
  the change is about.
- **Why:** the change test is
  `any(existing[key] != value for key, value in desired.items())`, which
  indexes whichever row matched by every `desired` key. A column missing
  from either `SELECT` raises `IndexError` for the rows that reach that
  branch, and the sync records it as that item's error. The unit tests catch
  it only if they seed a row down *that* branch.
- **Evidence:** plan `audible-import` T2 (`30365b0`, 2026-11-09). The plan
  named only the adopt `SELECT`; the builder found the `abs_id` one needed
  `asin` too.
- **Verify:**

```bash
grep -n -A22 'desired = {' app/services/audiobookshelf.py   # every key in `desired` and `optional`…
grep -n 'FROM items\(_live\)\? WHERE' app/services/audiobookshelf.py   # …is in both SELECTs above these
```

- **Status:** documented. A lint is possible (parse both column lists and
  the `desired` keys) but has not been built.

## G156 — When a Store Mode E2E test waits for "titles cached"

- **Rule:** seed at least one library row before loading `/store` in a test
  that waits for the status line's `titles cached`. Seed the row the test is
  *about* after the load if the test needs the device not to have it.
- **Why:** `store.js` writes `N titles cached` only when the cached library
  is non-empty; an empty one reads `No library data cached yet`. In the full
  file the wait passes because an earlier test has already seeded rows into
  the shared session server, so a new test is green in the suite and red
  alone — and a G31 mutation run of just that test is red for the wrong
  reason.
- **Evidence:** plan `store-flush-verdict` T4 (`e52748c`, 2026-11-10): the
  first mutation run of the new flush tests failed on the wait, not on the
  verdict. `_store_loaded` in `tests/e2e/test_store_pwa.py` seeds a baseline
  row once per server.
- **The same holds for accounts.** Earlier E2E files create viewer and
  editor accounts in library 1 on the shared server, so a test that counts
  *all* members (or users, or invites) is green alone and red in the suite.
  Assert on the rows this test made, located by name. Evidence: Households 2a,
  `test_sharing.py` counted `sharing-member` == 1 and read 4 in the full run
  (`2dc08638`, 2026-12-01).
- **Verify:**

```bash
python -m pytest tests/e2e/test_store_pwa.py -m e2e -q -k flush_reads_owned_row_as_owned
```

- **Status:** documented.

## G157 — When adding a new file under `tests/e2e/`

- **Rule:** give it `pytestmark = pytest.mark.e2e` at module level (or mark
  every test). Then run it with `-m e2e` and check that it collects.
- **Why:** `make test` excludes `tests/e2e/` by path, and `make test-e2e` runs
  `-m "e2e and not live"`. An unmarked E2E file therefore runs in **neither**
  gate. Both stay green, and the new test has never executed.
- **Evidence:** `audnexus-provider` T8, `c303aef`, 2026-11-13. The worker's
  first `-m e2e` run deselected both new tests.
- **Verify:**

```bash
/usr/bin/grep -L "pytestmark\|mark.e2e" tests/e2e/test_*.py   # expect no output
```

- **Status:** documented. **Lint candidate** for `make check-tests`: the
  Verify line above is the whole check.

## G158 — When mutation-testing `--require-hashes` against the universal lock

- **Rule:** to prove the hash check bites, rewrite one whole requirement block
  in `requirements.txt` as a single unhashed line (`bcrypt==4.3.0`, no trailing
  `\`, no `--hash=` lines). Do not delete one arbitrary `--hash=` line.
- **Why:** the lock is compiled `--universal`, so each pin lists a hash for
  every wheel and sdist. pip accepts a download that matches **any** listed
  hash, so deleting one line usually removes some other platform's artifact,
  and the build stays green. That green reads as "`--require-hashes` does
  nothing" when the mutation was the defect (G108).
- **Evidence:** `dep-lock-hashes` plan review (codex R1) and T2, `7b8838a`,
  2026-11-14. The whole-block rewrite failed `docker build` with
  `Hashes are required in --require-hashes mode … bcrypt==4.3.0`.
  The Verify line needs `--ignore-installed`: in an env that already has
  `bcrypt`, pip never downloads it, checks no hash, and the dry run passes —
  the same false green one level down (hit while writing this entry).
- **Verify:**

```bash
python - <<'PY'
import re,subprocess,tempfile
s=open("requirements.txt").read()
s=re.sub(r"bcrypt==4\.3\.0 \\\n(\s+--hash=\S+( \\)?\n)+", "bcrypt==4.3.0\n", s)
f=tempfile.NamedTemporaryFile("w",suffix=".txt",delete=False); f.write(s); f.close()
r=subprocess.run(["pip","install","--dry-run","--ignore-installed","--require-hashes","-r",f.name],capture_output=True,text=True)
print("trap holds" if "Hashes are required" in r.stderr and "bcrypt" in r.stderr else "check: no hash error")
PY
```

- **Status:** documented.

## G159 — When `make check-lock` passes and you read it as "the hashes are right"

- **Rule:** never hand-edit a `--hash=` line in `requirements*.txt`, and never
  compile a lock over one that still carries its hashes. The lock targets strip
  them first (`LOCK_IN_TMP` in the `Makefile`). A red `check-lock` on a PR that
  touched no dependency usually means PyPI added a file to a version already
  pinned; `make lock` is the repair in every case.
- **Why:** uv reads an existing `-o` file as preferences and keeps its hash
  lines verbatim, even with `--refresh`, so a compile over the committed lock
  could neither catch nor repair an invented or deleted hash. Stripping the
  hash lines keeps the version preferences and makes uv fetch every hash fresh.
- **Evidence:** `dep-lock-hashes` diff review, codex M1, 2026-11-14 (an
  invented `aiofiles` digest passed `make check-lock`). Fixed by
  `check-lock-hash-verify`, `5c5f777`, 2026-11-15.
- **Verify** (prints the check line while the lint holds):

```bash
make --no-print-directory -s check-lock-selftest >/dev/null 2>&1 && echo "check: check-lock caught the invented hash" || { echo "trap holds"; make --no-print-directory -s check-lock-selftest; }
```

- **Status:** linted: `make check-lock` (self-tested by `make check-lock-selftest`, in `make checks` and CI's `test` job).

## G160 — When `entrypoint.sh` decides whether a file in `data/certs/` is Shelf's to replace

- **Rule:** provenance is the `cert.sha256` marker that Shelf writes when it
  generates a certificate, never the certificate's name. A `CN=shelf` subject and
  issuer prove nothing. Replace the live pair only through the temporary files
  `.new-key.pem` and `.new-cert.pem`, after you have checked that the new
  certificate parses and its public key matches the new key. A failed renewal
  must leave `key.pem`, `cert.pem` and `cert.sha256` byte-for-byte unchanged.
  That includes a failure after the first `mv`: copy all three to `.old-*` before
  installing, and restore them if a later move or the marker write fails.
- **Why:** anyone can make a self-signed `CN=shelf` certificate, so a name test
  would overwrite a user's certificate and key. `openssl req` can rewrite
  `-keyout` and then fail on `-out`, which leaves a key and certificate that
  do not match. `-checkend` exits 1 for an unreadable file exactly as it does
  for an expiring one, so parse the file first. Two separate moves leave a window
  where the new key sits beside the old certificate; uvicorn then fails with
  `KEY_VALUES_MISMATCH` while the log says the old certificate is still in use.
- **Evidence:** `cert-renewal` plan review, codex R1 and R2, 2026-11-25. Built in
  `6c4a517`. Install rollback: diff review codex B1, 2026-11-25. Live check: `archive/completed/plan-cert-renewal-probes/t2-live.txt`.
- **Verify:**

```bash
python -m pytest tests/test_entrypoint.py -q -k "other_san_is_preserved or marker_mismatch or failed_renewal_keeps or unreadable or mismatched_new_keypair or restores_live_files" 2>&1 | tail -1
```

- **Status:** documented, and pinned by `tests/test_entrypoint.py`.

## G161 — When a line-based guard enforces a YAML invariant

- **Rule:** test the spellings YAML treats as the same key, and the scopes that
  can shadow a value — not only the formatter's canonical output. At minimum:
  whitespace before `:`, a quoted key, and a job- or step-level `env:` that
  redefines a name the workflow sets once at the top.
- **Why:** YAML grammar is wider than a source regex. A guard can be green on
  the repository's current formatting while it accepts an equivalent
  declaration that bypasses the invariant. GitHub's `${{ env.NAME }}` also
  resolves the nearest scope, so a lower `env:` changes the value without
  changing the line the guard reads.
- **Evidence:** 2026-11-27, `feat/ci-pinned-actions` diff review (codex M1,
  M2). PyYAML accepted `uses : actions/checkout@v7` and a job-level
  `PYTHON_VERSION: '3.13'`; `scripts/check_workflows.py` reported neither.
  Fixed in `5f50c63`, with fixtures for both, each seen red against the
  narrower regex and with the nested-scope rule disabled.
- **Verify:** parse each adversarial fixture as YAML first, then require the
  guard to reject it; mutation-check by restoring the narrower pattern.
- **Status:** enforced for `check_workflows.py`, with the fixtures in
  `tests/test_workflow_lint.py`. Rule 6 (time limits) reads YAML. Rules 1 to 5
  still read lines, because a parser drops the version comment, and rule 7
  refuses each of their keys that YAML sees and they cannot. A new line rule
  must therefore add its key to `_LINE_RULES`, or rule 7 does not guard it.
- **Also:** parse a fixture that has a list as a key with `yaml.compose`.
  `yaml.safe_load` refuses such a key, although it is valid YAML.

## G162 — When an E2E test waits on `navigator.serviceWorker.ready`

- **Rule:** bound the wait. `Promise.race([navigator.serviceWorker.ready,
  new Promise(r => setTimeout(() => r('not ready'), 10000))])`, then assert
  on the value. Never await `ready` bare inside `page.evaluate`.
- **Why:** `ready` resolves only once a worker *activates*. A worker whose
  `install` fails (a precache URL that 404s, a script error) never activates,
  so `ready` never settles and the test hangs until the outer timeout kills
  the run — a hang, not a red, and it takes the rest of the session's tests
  with it. The failure this wait exists to catch is exactly the one that
  makes it hang.
- **Evidence:** 2026-11-27, #165 T13 mutation pass: resolving `sw.js`'s
  PRECACHE against the wrong base made `install` fail, and
  `tests/e2e/test_base_path.py` hung past a 900 s `timeout` instead of
  failing. Bounded in the same task; the mutation then failed in 21 s.
- **Verify:** `grep -rn "serviceWorker.ready" tests/e2e/` — every hit sits
  inside a `Promise.race` with a timer, or is the argument of
  `wait_for_function`, which carries Playwright's own timeout
  (`test_store_pwa.py:66`). A bare `page.evaluate` has none.
- **Status:** active. Lint candidate (the grep above is mechanical).
- **Also:** a browser test that hangs names itself in the log after five minutes
  (`STILL RUNNING`, `tests/e2e/still_running.py`). It still hangs: bound the wait.

## G163 — When the same cookie name can exist at two paths

- **Rule:** read `access_token` / `csrf_token` through `app.auth.read_cookie`,
  never `request.cookies`. Under `SHELF_BASE_PATH` it takes the **first**
  occurrence in the raw `Cookie` header.
- **Why:** a browser sends the longer-path cookie first (RFC 6265 §5.4);
  Starlette's parser keeps the **last** of a repeated name. With the session
  scoped to the sub-path, any same-name cookie at `Path=/` — another app's on
  the shared host, or this Shelf's from before the setting — shadowed the
  real one: login looped back to the login page, and a foreign `csrf_token`
  answered 403 to every POST, because the page script reads the first cookie.
- **Evidence:** 2026-11-27, #165 diff review F1; fixed in `7d2ec4a`. The
  unit test of the day had pinned the wrong reading as intended.
- **Verify:** `grep -rn "request.cookies" app/` — only `read_cookie` itself.
  A unit test with an httpx jar sends one cookie per name; set the raw
  `Cookie` header, or use a browser (`test_foreign_root_cookie_does_not_shadow_the_session`).
- **Status:** active. Lint candidate (the grep above is mechanical).

## G164 — When an E2E test proves a URL the app builds

- **Rule:** drive the control that owns the request and watch for it
  (`page.expect_request`, or the prefix wrapper's report). A `fetch` or
  `new EventSource` the test writes inside `page.evaluate` is setup, never
  the assertion's subject. And observe every phase: a recorder reset after
  a shared setup step erases what the setup requested — assert it before
  the reset.
- **Why:** a test that builds the URL itself passes whatever the app does;
  a reset that follows setup makes setup's escapes invisible.
- **Evidence:** 2026-11-27, #165 diff review: the valuation `EventSource`
  unwrapped stayed green (claude E6), and a root-relative stylesheet in
  `setup.html` left all nine prefixed walks green (codex M2). Both fixed in
  `7d2ec4a`; both mutations then went red.
- **Verify:** judgement — in a new E2E test, name the app code that builds
  the URL under test.
- **Status:** active.

## G165 — When a test imports a package to build a fixture

- **Rule:** import only what `requirements-dev.txt` (or `requirements.txt`)
  installs. For an image, copy a file the repo already holds
  (`static/icons/icon-192.png`); do not draw one with Pillow.
- **Why:** the release machine's Python carries user-site packages the
  project never declared, so the local gate passes and public CI — which
  installs only the locks — fails. The failure surfaces after the sync
  push, on a commit that is already public.
- **Evidence:** 2026-11-27, 0.88.0: `tests/e2e/test_base_path.py` seeded a
  cover with `from PIL import Image`; local E2E 419 passed, CI E2E failed
  `ModuleNotFoundError: No module named 'PIL'` on sync `4bf4e0c`. Fixed
  forward in `2770efb` before tagging.
- **Verify:** `grep -rn "^\s*\(from\|import\) " tests/ | grep -v "app\|tests\|pytest\|playwright"`
  and check each third-party name against the locks.
- **Status:** active. Lint candidate (import names vs. the locks is mechanical).

## G166 — When a test or fixture wants the English interface

- **Rule:** set `SHELF_I18N=off` explicitly. Never `delenv("SHELF_I18N")` and
  expect English: an absent or empty `SHELF_I18N` means **on**.
- **Why:** `i18n.enabled()` inverted at the translated-interface-on-by-default
  change: only `0`/`off`/`false`/`no` turn it off. The unit client sends no
  `Accept-Language`, so a test that deletes the flag still renders English by
  accident unless it also stores a `users.language` or sends the header, and
  then it fails in a way that reads like a translation bug.
- **Evidence:** 2026-11-28, `fda80a5`. Open PRs #205 and #227 each add
  `test_the_ui_flag_off_keeps_english_tags`, which `delenv`s the flag to mean
  off (plan-review codex R3); both need `SHELF_I18N=off` on rebase.
- **Verify:** `grep -rn 'delenv("SHELF_I18N"' tests/` — each hit must expect the
  translated (on) behaviour, or be the conftest's isolation strip.
- **Status:** active.

## G167 — When a translated standalone template owns its own `<html>` element

- **Rule:** write the root as `lang="{{ current_locale()|replace('_', '-') }}"`.
  Never hard-code `lang="en"` on a template that calls `_()`, and never drop
  the `replace` filter (`zh_Hans` is not BCP 47; `zh-Hans` is).
- **Why:** templates extending `base.html` inherit its root; standalone ones
  (`login`, `setup`, `share`, `store`) do not. `/share/` skips Auth but its
  locale is set before the skip, so it rendered Italian text under an English
  root — wrong for screen readers and browser translation.
- **Evidence:** 2026-11-28, `818258b` (diff review codex B1, i18n-default-on);
  `store.html` also emitted `lang="zh_Hans"`.
- **Verify:** `grep -rn '<html' app/templates/` — every hit uses the line above.
- **Status:** active. Lint candidate (a template containing `_(` whose `<html`
  line lacks `current_locale()|replace` is mechanical).

## G168 — When an E2E test claims "no console error, no CSP violation, no 5xx"

- **Rule:** `attach_page_guard` records console errors and 5xx responses from
  page creation, but `assert_page_clean` fails only on **uncaught page errors**
  (`pageerror`) — a CSP violation and a `console.error` are console messages,
  and a 5xx is a response. A test that claims "no console error, no 5xx" calls
  `assert_page_quiet(pg)` (`tests/e2e/conftest.py`) instead of attaching its own
  `page.on("console", …)` / `page.on("response", …)` collectors late; the
  guard's recorders also see the login and first page load. Pattern:
  `tests/e2e/test_scan_film.py`'s `film_page` fixture. The 18 older hand-rolled
  handlers stay as they are. Revisit trigger: a second file adopting
  `assert_page_quiet` means auditing those 18 before making it the default.
- **Why:** the helper's name reads like a whole-page health check, so plans and
  tests over-claim it. The #210 impl plan's T3 did exactly that; the plan
  review caught it before the run.
- **Evidence:** plan-triage codex-R2, `ad426fc3` (2026-11-28).
- **The converse trap: an expected 4xx is a console error.** A browser
  `page.goto` that answers the 404 a test expects makes Chromium log a
  `console` message of type `error` ("Failed to load resource"), so the same
  test's empty-console assertion goes red. Check an expected miss with
  `context.request.get(url)` (no document load), as
  `tests/e2e/test_item_visibility.py` does, and attach the console/5xx
  collectors only to the page that must be clean. Evidence: plan-review
  codex-R3, `abd9f3d5` (2026-12-04, `tests/e2e/test_share.py`).
- **Evidence (helper):** #266, `15d22263` (2026-12-06).
- **A 5xx pin must assert on the 5xx recorder's own line, not the status
  number.** A 5xx *document* load also logs a Chromium console error whose text
  contains "status of 503", so a test asserting only `"503" in message` stays
  green with the 5xx recorder removed. Assert on `f"503 {url}"`, the recorder's
  `status url` line. Evidence: #266 mutation run, `15d22263`
  (`test_component_load_guard.py::test_quiet_records_a_5xx_response`).
- **Status:** documented. Lint candidate: a test whose docstring says "CSP" or
  "console" and calls only `assert_page_clean`.

## G169 — When a pure-ASGI stage wants to stop the app mid-body by raising from `receive`

- **Rule:** don't raise from a wrapped `receive` to abort a request. Send the
  response yourself, hand the app `{"type": "http.disconnect"}` from then on,
  drop every `send` the app makes afterwards, and suppress the exception the
  app raises in reply — only once you have cut the body off.
- **Why:** two layers rewrite the exception before it gets back to you.
  `BaseHTTPMiddleware` pulls `receive` inside anyio task groups, so an
  exception raised there comes back as a nested `ExceptionGroup`, which a plain
  `except YourError` does not match. And FastAPI turns any exception other than
  `HTTPException` raised while it parses a form or JSON body into a
  `400 There was an error parsing the body` (`fastapi/routing.py`, the
  `except Exception` around body parsing). So the same raise ends as a 500 on
  one route and a 400 on another, and neither is the status you meant.
- **Evidence:** plan `request-edge-hardening` T3, 2026-11-29 (`2d4b38e4`):
  `BodyLimitMiddleware`'s first shape raised `_BodyTooLarge` from
  `counting_receive`, and the chunked-body tests got an `ExceptionGroup`
  traceback. Pinned by
  `tests/test_body_limit.py::test_a_chunked_login_form_over_the_ceiling_is_413_not_400`
  and `::test_a_chunked_body_over_the_ceiling_is_refused_inside_a_route`.
- **Verify:** `grep -n "http.disconnect" app/body_limit.py` still matches.
- **Status:** active.

## G170 — When a unit test asserts an INFO row in `log_entries`

- **Rule:** raise the `app` logger to INFO for that test
  (`caplog.set_level(logging.INFO, logger="app")`) before the request, or the
  row is never written and an assertion that it is *absent* or *bounded* passes
  vacuously.
- **Why:** under pytest the `app` logger's effective level is above INFO, so
  `SQLiteHandler` receives WARNING records but never INFO ones. A test that
  reads WARNING rows works, and the INFO sibling written beside it in the same
  shape quietly reads an empty table.
- **Evidence:** plan `request-edge-hardening` T6, 2026-11-29 (`264d6c81`):
  the success-login and setup log lines are INFO.
  `tests/test_login_log_bounds.py` uses an `info_logging` fixture for those
  two cases.
- **Verify:** `grep -n 'set_level(logging.INFO, logger="app")' tests/test_login_log_bounds.py`
  still matches.
- **Status:** active.

## G171 — When a test forces an interval check by zeroing a `time.monotonic()` timestamp

- **Rule:** to make "the interval has passed" true, set the stored timestamp to
  `time.monotonic() - INTERVAL - 1`, never to `0.0`.
- **Why:** `time.monotonic()` counts from an arbitrary point, which on Linux
  is host boot. `0.0` means "long ago" only on a machine up for longer than
  the interval. A workstation up for days passes; a fresh CI runner, up for
  minutes, fails. The test is green locally and red only in CI.
- **Evidence:** 0.96.0 release, 2026-11-29: two `tests/test_login_log_bounds.py`
  prune tests set `log_handler._last_prune = 0.0` against a one-hour interval
  and failed on the public `test` job after the sync push, before the tag.
  Reproduced locally by pinning `time.monotonic` to 100.0.
- **Verify:** `grep -rn '_last_prune", 0.0' tests/` prints nothing.
- **Status:** active. Lint candidate (the grep above).

## G173 — When one test needs both an admin session and an anonymous request

- **Rule:** create everything the admin must create **first**, then call
  `client.cookies.clear()`. `admin_client`, `editor_client`, `viewer_client`
  and `client` are one `TestClient` object (`tests/conftest.py`: each sets a
  cookie on `client` and returns it), so clearing cookies "on the anonymous
  client" signs the admin out too.
- **Why:** the admin's next request (`POST /api/share`, say) gets Auth's 303
  to `/login`, which a `status_code == 303` assertion reads as success; the
  failure surfaces later as a missing row (`fetchone()` → `None`).
- **Evidence:** SR-covers T6 (`e676ea90`, 2026-11-29): an `anon` fixture that
  cleared cookies at setup broke every link creation in
  `tests/test_share_cover.py`; fixed with an `_anon(admin_client)` helper
  called after the admin requests, as `tests/test_share_links.py` already
  does inline.
- **Verify:** `grep -n "def _anon" tests/test_share_cover.py`.
- **Status:** active.

## G174 — When code opens a connection and then enters `household_scope()`

- **Rule:** the household scope is fixed when a connection opens. `get_db()`
  copies the `current_household` contextvar into the connection's TEMP
  `_scope` once, at open, so `with household_scope(hid):` must *enclose* the
  `get_db()` it means to scope. A loop over households reads
  `household.all_household_ids(db)` on one connection, closes it, and opens a
  new connection per household inside the scope. The only writer that
  changes a connection's scope mid-transaction is the boot connection's
  `household.set_scope`.
- **Why:** a scope entered after the connection opened changes the
  contextvar and nothing else: every view on that connection still reads the
  old household (or none, and an empty library). It fails quietly, as an
  empty page, not as an error.
- **Evidence:** Households 1a T2 (`f0558015`, 2026-11-30):
  `tests/test_household_scope.py::test_the_scope_is_fixed_when_the_connection_opens`.
  T3's share route resolves the link on one connection and reads the page on
  a second, scoped one, for this reason.
- **Verify:** `python -m pytest tests/test_household_scope.py -q`.
- **Status:** active.

## G175 — When a test or seed helper calls an app service on a bare `sqlite3.connect`

- **Rule:** give the connection a household scope first. A service that reads
  through a `*_live` view, or carries the household predicate, sees nothing on
  a connection with no TEMP `_scope`, and fails with `no such table:
  temp._scope` where it reads `_scope` directly. In E2E use
  `tests/e2e/conftest.py::scoped_connect(db_path)`; in a unit test use
  `get_db()` inside `household.household_scope(1)` (the suite's ambient
  household is 1 already).
- **Why:** raw-SQL seeding *into* tables is fine (columns default to household
  1); it is calling *app code* on the raw connection that breaks.
- **Evidence:** Households 1a, the T13 phase-boundary E2E run (2026-11-30):
  8 failures in `test_author_filter`, `test_card_creator_links` and
  `test_creator_caption_prefix`, all seeding through
  `author_index.reindex_item` on `sqlite3.connect`. Fixed in `be7e82a7`.
- **`scoped_connect` gives the scope table and no views.** `get_db()` creates
  the `*_live` views, so a seed calling a service that reads one uses
  `with household.household_scope(1), get_db(data_dir / "shelf.db") as conn:`.
  A service can start reading a view several calls down: when the copy funnel
  began to check locations, seven E2E files had to change (`4326655b`,
  2026-12-24).
- **Verify:** `grep -rn "sqlite3.connect" tests/e2e/*.py | grep -v conftest` —
  read each hit that is followed by an `app.services` call.
  `python -c 'from tests.e2e.conftest import scoped_connect; print([r[0] for r in scoped_connect(":memory:").execute("SELECT name FROM sqlite_temp_master")])'`
  lists `_scope` alone.
- **Status:** active.

## G176 — When a lost-race handler re-reads the winner of a key that is still global

- **Rule:** most identifier keys are per household since Households 1b, so
  a lost race on them is always won by a row this household can see. The
  keys that still span every household are copy barcodes, MusicBrainz
  release ids, Komga and RomM ids, and `authors.name_key`. For those, an
  `except sqlite3.IntegrityError:` that re-reads the winner through a scoped
  view finds nothing when another household won, and `if existing is None:
  raise` becomes a 500. Pre-check the key on the physical table, answer
  "ours or not" only, and never name another household's holder
  (`_barcode_conflict`, `music._release_holder`).
- **Why:** design decision 14 of 13a said "let the INSERT raise and the
  caller's lost-race handler answers". Every handler re-read through the
  scoped view, so none could answer.
- **Evidence:** Households 1a T12 (`fbd19831`, 2026-11-30) found four add
  paths ending in 500. Households 1b (`139770fc`, `97e89a81`, 2026-11-30)
  retired the ISBN/UPC/name refusals once those keys led with
  `household_id`.
- **Verify:** `python -m pytest tests/test_household_shared_keys.py -q`.
  Its two still-global cases must pass, and the retirement census must find
  none of the retired refusals.
- **Status:** active for the still-global keys.

## G177 — When adding an entry to an allowlist dict literal in `scripts/check_items_live.py`

- **Rule:** search the dict for the path key before adding one. A second
  `"app/…/x.py": {…}` key in the same literal silently replaces the first —
  Python keeps the last — and the shadowed entries vanish without a mismatch
  (the lint only checks entries it can see).
- **Why:** the shadowed reads then show up as violations far from the edit, or
  not at all if the new entry happens to span them.
- **Evidence:** Households 1a T14 (2026-11-30): a new
  `"app/services/romm_records.py"` key shadowed the existing one; caught by
  the violation it uncovered, then merged.
- **Verify:** `python3 -c "import ast;t=ast.parse(open('scripts/check_items_live.py').read());print([k.value for n in ast.walk(t) if isinstance(n,ast.Dict) for k in n.keys if isinstance(k,ast.Constant) and [x.value for x in n.keys if isinstance(x,ast.Constant)].count(k.value)>1])"` (expect `[]`).
- **Status:** active. **Lint candidate:** fold that duplicate-key check into
  `scripts/check_items_live.py` itself.

## G178 — When a migration rebuilds a table (rename, drop, recreate)

- **Rule:** never hand-write the SQLite rebuild dance. Write a `KeySpec` and
  add `_key_step(table)` to `MIGRATIONS`. `_apply_callable` runs it in one
  transaction with `foreign_keys` off and `legacy_alter_table` on, and
  `_rebuild_key` re-creates indexes from their stored SQL and restores
  `sqlite_sequence`.
- **Why:** four traps, each silent:
  1. **A rename re-checks every view, the TEMP ones included.** `get_db()`
     creates per-connection TEMP `*_live` views over `items` and friends, so
     `ALTER TABLE items_new RENAME TO items` fails with `error in view
     items_live: no such table` unless `legacy_alter_table=ON`.
  2. **`DROP TABLE` with `foreign_keys` on deletes every cascade child.**
     The pragma is a no-op inside a transaction, and `_backfill_versions`
     always holds one, so the envelope commits first and reads the pragma
     back (it raises if foreign keys are still on).
  3. **A rebuild resets `sqlite_sequence`,** so a freed `AUTOINCREMENT` id
     would be reused unless the old sequence value is copied across.
  4. **The `CREATE` head is the only thing renamed.** A self-reference
     (`locations.parent_id REFERENCES locations`) must keep pointing at the
     final name.
- **Evidence:** Households 1b T1–T4 (`97c12dd6`, `da60d540`, `f065955e`,
  `e34370be`, 2026-11-30). Trap 1 failed the first boot of T3. Trap 2 would
  have lost every child of `items` on a pre-version-tracking database
  (plan P3).
- **Verify:** `python -m pytest tests/test_key_rebuild.py
  tests/test_migration_callables.py tests/test_household_keys_migration.py -q`.
  Turning `legacy_alter_table` off in `_apply_callable` must make the last
  file red.
  **A rebuild test must prove the rebuild ran:** the autouse fixture boots
  the head schema, where every key already exists and `_rebuild_key` is a
  no-op. So the tests build a v78 database (`tests/legacy_v78.py`) and
  assert `not _has_key` before and `_rebuild(...) is True`. Before this, 7
  cases skipped and 4 passed on a no-op, and deleting the `sqlite_sequence`
  restore stayed green (diff review, 2026-11-30).
- **Status:** documented. The helper is the mechanism; no lint.

## G179 — When a migration asserts the database's foreign keys are clean

- **Rule:** compare `PRAGMA foreign_key_check` before and after the step,
  and fail only on a **new** row. Never require it to be empty.
- **Why:** real databases are not clean. `data-dev/shelf.db` had 13 orphan
  rows from before foreign keys were enforced on every connection. A
  must-be-empty rule would roll back every rebuild there, and the server
  would not boot. Repairing the orphans first would rewrite user data that
  the migration does not own.
- **Evidence:** Households 1b plan, assumption 1 (P10). `_apply_callable`
  diffs the check (`97c12dd6`, 2026-11-30).
  `tests/test_migration_callables.py::test_a_violation_that_predates_the_step_passes_through`.
- **Verify:** that test passes, and
  `test_a_step_that_orphans_a_child_rolls_back` fails if the diff becomes
  "ignore all".
- **Status:** documented.

## G180 — When a new index or unique key leads with `household_id`

- **Rule:** read the query plan of the hot list reads (Browse, the ISBN
  lookup) with **statistics present**. The boot runs `ANALYZE` after the
  migrations for this reason; do not remove it.
- **Why:** with no `sqlite_stat1`, SQLite assumes an equality on a leading
  column is selective. With one household, `household_id = ?` matches every
  row, yet the planner walked the new household index and sorted in a temp
  B-tree instead of scanning `idx_items_title` in order. That cost 0.02 ms →
  1.5 ms at 20,000 items, and 7.6 ms at 100,000.
- **Evidence:** Households 1b T3 (`f065955e`, 2026-11-30).
  `tests/test_household_items.py::test_a_browse_read_keeps_its_ordered_index_once_analyzed`.
  `ANALYZE` costs 76 ms at 100,000 items per boot.
- **A per-user view column is a correlated subquery, not a JOIN**
  (Households 2b, `7484e8d9`, 2026-12-01). Spelling `items_live`'s personal
  columns as a `LEFT JOIN user_item_state` made SQLite MATERIALIZE the whole
  view wherever `items_live` is itself the right operand of a `LEFT JOIN`
  (6 sites in `app/`). Measured at 20k items: the tag counts went 9 → 29 ms
  and the scan log 0.06 → 32 ms. Correlated subqueries keep those plans; the
  cost moves to status-filtered reads, which went 2 → 7–10 ms. Before
  changing a scoped view's shape, run `EXPLAIN QUERY PLAN` on every
  `LEFT JOIN items_live` site and look for `MATERIALIZE`.
- **Verify:** that test and `test_init_db_gathers_planner_statistics` pass.
  Deleting the `ANALYZE` in `prepare_database()` makes the second one red. The first
  runs its own `ANALYZE`, so it pins the planner, not the boot step.
- **Status:** documented. With two equal households Browse still sorts
  (1.56 ms at 20k); a `(household_id, title)` index is item 14's call.

## G181 — When an Alpine `x-init` (or any expression) calls two things

- **Rule:** write one component method that does both, and call it alone:
  `x-init="load()"`. Never `x-init="loadUsers(); loadLibraries()"`.
- **Why:** the Alpine **CSP build**'s expression parser rejects `;`. The
  directive throws at runtime, and the component never initialises.
  `make check-alpine` does not flag it, so the gate stays green. Only an E2E
  that opens the page (and its page guard) sees the error.
- **Evidence:** Households 2a T12 (`85c51f47`, 2026-12-01). The first Users-tab
  rework broke every `/settings` E2E at teardown; the fix was one awaiting
  `load()` method in `usersPanel`.
- **Verify:** `grep -rnE 'x-(init|on:[a-z]+|data)="[^"]*;[^"]*"' app/templates/`
  returns nothing.
- **Status:** documented. **Lint candidate**: `scripts/check_alpine_csp.py`
  could refuse `;` inside a directive value.

## G182 — When a JSON setting or request body maps keys to integer ids

- **Rule:** refuse `bool` before you accept `int`: check
  `isinstance(v, bool)` first, or use `type(v) is int`. Do it at every
  consumer of the parsed value, not only in the parser.
- **Why:** in Python `bool` is a subclass of `int`, and `True == 1`. JSON
  `true` therefore passes `isinstance(v, int)` and also passes a membership
  test against the set of real ids, so a library mapped to `true` would sync
  into household 1, and no error would be raised.
- **Evidence:** Households 2c T1 (`30a11aa9`) and T3 (`0078b15f`),
  2026-12-01. `library_targets` and the libraries POST both reject a bool.
  Mutation-checked in T3: removing the bool check turned the `value True`
  test red.
- **Verify:** `grep -n "isinstance(.*bool)" app/services/audiobookshelf.py app/routers/sync.py`
  shows the guard in both places.
- **Status:** documented.

## G183 — When unrelated unit tests ERROR at setup, all at once

- **Rule:** before debugging code, run `df -h /tmp` and
  `du -sh /tmp/pytest-of-$USER`. If `/tmp` is full, clear the
  `pytest-<N>` directories while no pytest is running
  (`pgrep -f pytest` is empty), then re-run the gate.
- **Why:** every run of `make test` (xdist) and `make test-e2e` leaves a
  basetemp of 3.5 to 4.6 GB under `/tmp/pytest-of-$USER`. When E2E runs in
  throwaway worktrees alongside the unit gate, they build up faster than
  pytest prunes them. `/tmp` is a 32 GB tmpfs here. Once it is full, fixtures
  fail with `Disk quota exceeded`, which looks like a code regression in
  whichever tests happened to run.
- **Evidence:** Households 2c T2, 2026-12-01. 25 GB in 14 basetemps, and
  setup ERRORs across provider tests the change did not touch. After clearing
  them, `/tmp` was at 3% and the gate went green (8,561).
- **Verify:** `df -h /tmp` reads under 80% before a long gate.
- **Status:** documented. Environmental, so no lint can cover it.

## G184 — When a route accepts a repeated form field that can exceed 1000 values

- **Rule:** read the form in the handler with
  `await request.form(max_fields=<your cap> + 1)` and catch
  `starlette.exceptions.HTTPException` whose `detail` starts with
  "Too many fields". Do not declare the field as a `Form()` parameter. Pin the
  ceiling with a test that **raises** the cap above 1000 and posts more than
  1000 fields (it must succeed). A test at the real cap stays green even when
  the `max_fields` argument is deleted.
- **Why:** FastAPI parses a `Form()` parameter before the handler runs, at
  Starlette's default `max_fields=1000`. Inside an app scope, Starlette
  re-raises its `MultiPartException` as a 400 `HTTPException`, so htmx swaps
  nothing and the user sees a click that did nothing (G145). The business cap
  and the parser's field ceiling are two different limits. `CSRFMiddleware`
  also parses the form at the default when no `X-CSRF-Token` header is sent.
  That is the plain-HTML-form path only, since htmx always sends the header.
- **Evidence:** `649201c6` (2026-12-02), bulk Trash restore. Plan review
  codex-R1 found it. Mutation check: removing `max_fields` left the cap-level
  tests green and turned the raised-cap test red.
- **Verify:** `grep -n "max_fields" app/routers/trash.py`
- **Status:** documented. Lint candidate: refuse `list[...] = Form(` in
  `app/routers/`.

## G185 — When code needs to know which host opened the socket (a trusted proxy)

- **Rule:** read the socket peer only from `scope["shelf.socket_peer"]` /
  `scope["shelf.peer_trusted"]`, which the outermost `PeerCapture` stage
  records **before** it runs uvicorn's `ProxyHeadersMiddleware`
  (`app/proxy_trust.py`). Never `request.client` (it is the forwarded client by
  then) and never a header. Keep uvicorn's own server-level rewrite off:
  `--no-proxy-headers` in `entrypoint.sh` and in the E2E `_boot_server`.
- **Why:** a server-level rewrite runs before any app code. A request from an
  address uvicorn trusts (by default `127.0.0.1`) carrying
  `X-Forwarded-For: <the proxy's address>` would be rewritten first, so the
  "socket peer" the app records would be forged and the identity header
  trusted (design D10). Outside Docker the docs make the flag a requirement
  whenever proxy sign-in is on.
- **Testing two peers on one machine:** bind the client socket to a second
  loopback address (`source_address=("127.0.0.2", 0)`); a `127.0.0.1`
  listener then sees the peer as `127.0.0.2`. Linux only; skip with a named
  reason where the bind fails (`tests/e2e/header_proxy.py`).
- **Evidence:** proxy-header-auth T1–T3, T10 (`156d7d3e`, `f17da57e`,
  `9f3b3867`, `96a4e88b`, 2026-12-02).
- **Verify:** `grep -n -- "--no-proxy-headers" entrypoint.sh tests/e2e/conftest.py`
  shows both `exec gosu shelf uvicorn` lines and the `_boot_server` argv.
- **Status:** documented.

## G186 — When a route outside AuthMiddleware resolves its own session

- **Rule:** call `auth.identify(request)` (through the module, G37), never
  `get_current_user`, and ask `auth.from_proxy_peer(request)` rather than
  `request.state.proxy_peer`. `/join/` (`join._session`) is the case today.
- **Why:** prefixes in `_SKIP_AUTH_PREFIXES` never reach `AuthMiddleware`, so
  nothing sets `request.state.identity`, `auth_via` or `proxy_peer` there. A
  route that reads the cookie itself would honour a session the proxy path
  refuses, and show a signup form to a header-signed-in user (triage R2,
  copilot-R1). `set_auth_cookie` keys its skip on `from_proxy_peer` for the
  same reason.
- **Evidence:** proxy-header-auth T5, T6, T9 (`da3e8f02`, `c9977d7a`,
  `481ab8dd`, 2026-12-02).
- **Verify:** `grep -n "get_current_user" app/routers/join.py` prints nothing.
- **Status:** documented.

## G187 — When a route or task reads items with no user in scope

- **Rule:** decide which audience it serves, and enter the matching scope
  **around** its `get_db()`. A route for an anonymous visitor (a share page, a
  public cover) enters `household.public_scope()`. Work that must see every
  row, such as a sync started by a request, enters `household.user_scope(None)`.
  A physical read of `items` that serves a person takes
  `household.visible_sql(alias)`, and its allowlist entry in
  `scripts/check_items_live.py` carries the matching `[visibility: …]` tag.
- **Why:** `temp._scope.sees_private` is written once, when the connection
  opens. With no user and no `public_scope()` it is 1, which is the open
  default (row 14d): background loops must see private rows, or a sync re-adds
  an item it cannot see. So a new anonymous route that forgets
  `public_scope()` serves private items to the whole internet, and nothing
  fails. In the other direction, a sync run inside a viewer's request scope
  misses private rows and hits the unique key on adopt (T4: `IntegrityError` on
  `(household, isbn, media_type)`).
- **Evidence:** item-visibility T1, T3, T4 (`3847a894`, `c4409a16`,
  `4b6d1981`, 2026-12-02); each mutation that removed a wrapper went red.
- **Verify:** `grep -n "public_scope()" app/routers/share.py` lists
  `share_page` and `share_cover`; `make check-deleted` and
  `tests/test_visibility_allowlist.py` are green.
- **Status:** documented.

## G188 — When a keyboard-operated htmx control swaps itself and must keep focus

- **Rule:** a button that swaps its own container (`hx-swap="outerHTML"`) and
  must keep keyboard focus needs **two** things: a stable `id` (htmx 2 restores
  focus by id only) **and** `data-busy-keep-enabled`, which exempts it from the
  busy listener in `static/js/app.js`. Without the second, the listener sets
  `disabled` on the clicked button before the request; Chromium drops focus
  from a disabled element, htmx captures no focused id, and focus falls to
  `<body>` after every keyboard activation. Use the opt-out only on idempotent
  controls (re-sending the same value is harmless); `aria-busy` is still set.
  A **relative** control (move up, add one) may keep enabled only when it
  carries a precondition the server checks, as the Up Next moves do with `at`
  (the place the reader saw): a press repeated after a lost reply then writes
  nothing. The busy release on `htmx:afterRequest` re-enables every control
  after a network error anyway, so the opt-out is not the only path to a
  second send.
- **Why:** the stable id alone looks sufficient and a unit test of the markup
  passes; only a real-browser keyboard assertion (`to_be_focused` after the
  swap) sees focus land on `body`.
- **Evidence:** row 17 slice 1 (reading-life). codex-R6 added stable ids in T3
  (`613cac30`); T10's keyboard step still went red until the opt-out landed
  (`56845bd2`, 2026-12-02). Pinned by `tests/e2e/test_rating.py`. The Up Next
  Move up/down buttons were relative and opted out, so one lost reply and a
  second press moved a book two places; fixed with the `at` precondition
  (`4e123613`, 2026-12-12), pinned by
  `tests/e2e/test_up_next.py::test_second_press_after_a_lost_move_reply_moves_once`.
- **Verify:** `grep -rln "data-busy-keep-enabled" static/js/app.js app/templates`
  (expect the listener in `app.js`; fourteen fragments: `rating_control`, `trip_row`, `audit_report`,
  `gift_row`, `reading_goal`, `reading_status`, `up_next_control`,
  `up_next_list`, `digitization_control`, and under `settings/` `integrations`,
  `library`, `buy_links`, `price_alerts`, `release_radar`; and the
  barcode forms in `scan.html` and `shelf_fill.html`. `finish_panel` matches
  too, but only in a comment that says why it goes without. Each must be
  idempotent or check a precondition; the barcode forms are safe because
  `scan-queue.js` empties the field at submit).
- **Status:** documented. The item page's copies block is solved another way: its
  answer removes the pressed control, so the server names the next one
  (`items_common.with_focus`, event `shelfFocus`), and `app.js` focuses it only
  while `<body>` has the focus. `autofocus` in an answer acts only if the person
  has not moved on since the request was sent, or if the swap removed what they
  had moved to; a listener in `app.js` takes it off otherwise
  (`tests/e2e/test_late_focus.py`). Other self-swapping keyboard controls were not
  audited.

## G189 — When an E2E test acts on a button right after an htmx swap inserted it

- **Rule:** after a swap, wait for the inserted content to be *bound* before
  clicking or pressing Enter on it: `expect(page.locator(".htmx-added")).to_have_count(0)`,
  called after an assertion that proves the swap landed. Asserting the new
  markup (an `aria-pressed`, a text) is not enough.
- **Why:** htmx 2.0.4 inserts swapped content at once but processes its
  `hx-*` attributes in the settle step, on a `settleDelay` timer (20 ms).
  Inside that window the markup assertions pass and a click does nothing — the
  request is never sent, and the next `expect_response` times out at 30 s with
  a healthy server. It is load-sensitive, so it flakes rather than fails.
  The same window is why a server event that acts on swapped-in content goes in
  `HX-Trigger-After-Settle`, not `HX-Trigger-After-Swap`, as `shelfFocus` does
  (`items_common.with_focus`).
- **Evidence:** `tests/e2e/test_rating.py` failed 5/10 at `56845bd2`; with
  `defaultSettleDelay = 1500` it failed every run; the `_bound(page)` helper
  made it 16/16 (reading-life diff-fix, 2026-12-02).
- **Verify:** `grep -n "htmx-added" tests/e2e/test_rating.py`.
- **Status:** documented; lint candidate. Other E2E files that act inside a
  just-swapped fragment were not audited; a shared helper in
  `tests/e2e/conftest.py` would be the follow-up.

## G190 — When pinning an archive refusal that must happen before the record's first write

- **Rule:** an import refusal has two paths, and a pin must reach the one it
  claims to guard. A record the **plan** already refused arrives at
  `apply_plan` unpaired and is reported from there; only a record the plan
  *accepted* reaches the paired path, where the per-record checks run before
  `get_location_id`: the platform decision in `archive_apply._apply_record`,
  then `archive_plan._record_preflight` (copies, rating, visibility, the
  funnel's checks) in `_apply_create` / `_apply_item_update`. To pin the
  paired path, stage a plan that accepts the record and then change the
  world before apply: apply a server admin's plan as a non-admin, or delete
  the platform between plan and apply.
- **Why:** the obvious pin (a non-admin imports an unknown platform) is
  refused at plan time, so moving the paired-path check below the location
  write leaves it green. A refused record then leaves a stray location row,
  the exact G85 hole the check exists to close.
- **Evidence:** archive-fidelity T3 (`2973622c`, 2026-12-02): mutation (a)
  survived until `test_a_create_a_stale_admin_plan_accepted_is_refused_before_its_location`
  and `test_an_update_whose_platform_vanished_since_the_plan_writes_no_location`
  were added. T5's restored-row guard had the same shape and needed a
  `_classify` monkeypatch to be reachable.
- **Both pins guard the platform refusal, not `_record_preflight`.** Each
  record is refused by `_platform_decision` in `_apply_record`, which returns
  before the create/update dispatch. So moving `_record_preflight` below the
  location write in `_apply_create` or `_apply_item_update` leaves these two
  green (G108). Other pins hold that order: six tests on the update path
  (F-3 part 1, T7), and G85's pin for `_record_preflight` above `insert_item`
  on the create path. A mutation of the paired platform decision in
  `_apply_record` — let a `refused` action fall through to the dispatch
  instead of returning — turns both red. Since F-3 part 2 each record runs
  in a savepoint, so the fall-through record's write failure rolls back:
  the location is gone and the rewind leaves one error, the funnel's raise
  in place of the refusal. Counts alone no longer see the mutation; each
  pin fails on the refusal's own words — the create pin on `"server
  admin"`, the update pin on its exact `errors` list.
- **Verify:** `grep -n "stale_admin_plan\|vanished_since_the_plan" tests/test_archive_fidelity.py`,
  then drop the `return` under `if action == "refused":` in the paired
  platform block of `app/services/archive_apply.py::_apply_record` (the one
  after the deselection checks, not the unpaired one under `if record is
  None:`), clear `__pycache__` (G97), and run both pins: both must fail,
  each on its message assertion. Restore, clear `__pycache__` again, and
  both pass.
- **Status:** documented. Part 1 of F-3 (`archive-split`) moved the paired
  path into `_apply_record` (the platform refusal) and `_apply_create` /
  `_apply_item_update` (`_record_preflight`), and kept both pins. The plan's
  mutations (a)/(b), which moved `_record_preflight`, never reached them;
  re-aimed at the platform decision in `_apply_record` as (a2)/(b2) at T7,
  both turned red. Part 2 (`archive-record-savepoint`, T8) runs the paired
  path inside the record savepoint: under the Verify mutation the update
  pin went green on counts (plan triage codex-R11), so it now asserts the
  refusal's exact message, and the mutation reds both pins again.

## G191 — When adding a Browse parameter, or a route-scoped claim about a shared helper

- **Rule:** Browse has two render paths: the scripted `browsePage` root and
  the native no-JS form and list. A parameter the native form would carry
  needs a visible result there, or it must stay out of that form. And before
  calling a change "`/api/scan` only", grep every caller of the function that
  holds it: `_file_game` is reached from `/api/scan` and from
  `POST /api/board-games/add`.
- **Why:** an inert parameter survives a submit and changes nothing on
  screen; a route-scoped claim about a shared helper is wrong the moment a
  second route calls it. `/api/v1/items` refuses any name outside `FILTERS`,
  `sort`, `page` and `per_page` with 422 `invalid_parameter`, so a
  Browse-only rider is refused there, by design.
- **Evidence:** households-cross-library plan reviews (2026-12-03): the
  Codex review found the planned no-JS hidden `all_libraries` input inert
  (triage R6, landed in T6 `0970f55f`); the Claude review found the
  board-game pick path (R2, landed in T4 `24f4feeb`).
- **Verify:** `grep -n "all_libraries" app/templates/browse.html` shows no
  input inside `<noscript>`; `grep -rn "_file_game(" app/routers/` lists both
  callers.
- **Status:** documented.

## G192 — When an outbound HTTP header carries a user-chosen display string

- **Rule:** a header value must be ASCII before httpx will send it. A title
  with a `·`, an em dash or a non-ASCII library name raises
  `UnicodeEncodeError` while the request is built, before any POST. Encode
  it (ntfy accepts an RFC 2047 encoded-word, `=?UTF-8?B?…?=`, in `X-Title`)
  and send an ASCII value byte-for-byte unchanged.
- **Why:** a send helper stubbed in a test never builds the header, so every
  routing test stays green while every real labelled ntfy send fails, and
  `send_notification` turns the raise into a quiet `False`.
- **Evidence:** households-notify-routing plan review (codex R1,
  2026-12-03): `httpx.Request("POST", url, headers={"X-Title": "Shelf ·
  Riverside: …"})` raised; fixed in T1 `84f2dbee` (`notify._ntfy_title`).
- **Verify:** `grep -n "_ntfy_title" app/services/notify.py`;
  `tests/test_notify_routing.py` sends a non-ASCII title through a real
  `send_notification` against a mocked transport and reads the raw header.
- **Status:** documented.

## G193 — When a column line in a `MIGRATION_TABLES` CREATE (or a `_COPY_*` key-rebuild text) gets an inline SQL comment

- **Rule:** put a column's NULL meaning (G146) in a Python comment above the
  migration entry or a `--` line above the CREATE, never as an inline `--`
  comment on the column line itself.
- **Why:** `tests/conftest.py::bootstrap_sql_before` strips later columns out of
  the bootstrap CREATE with regexes that end at the column's comma. An inline
  comment after the comma (or a comma inside the comment) leaves a fragment
  behind, and every legacy fixture built from that CREATE breaks or silently
  keeps the column it was meant to lack (G98).
- **Evidence:** households-borrow-requests plan review R5 / gemini-R5
  (2026-12-03); T1 `5961076d` kept the `borrowers.user_id` line comment-free in
  all three copies.
- **Verify:** `grep -n "user_id INTEGER REFERENCES users(id) ON DELETE SET NULL" app/database.py`
  shows no `--` on those lines; `tests/test_borrow_requests_migration.py`
  pins the fixtures that predate the column.
- **Status:** documented.

## G194 — When an archive preview and its apply resolve the same rows by name

- **Rule:** the preview and the apply call one resolver. For borrowers that is
  `archive_borrowers.resolve_borrower`, with `borrower_key` as the fold. The fold is
  SQLite's `NOCASE`, which folds ASCII `A–Z` only, never Python's `casefold()`.
  Both sides claim rows by row id. The preview also adds each row it would
  create under a provisional id, so later names in the same archive see it.
- **Why:** `NOCASE` and `casefold()` disagree on non-ASCII names (`Élodie`
  and `élodie`). A preview that claims by name and an apply that claims by row
  id disagree even on ASCII case twins. Either way the preview names rows that
  apply never creates, and the user approves an import that does something else.
  `_location_fold` already existed for the same reason on locations.
- **Evidence:** households-borrow-requests diff review codex-B1 and gemini-F3
  (2026-12-03). Preview predicted `Sam (2) (2)` and apply created nothing;
  preview predicted `élodie (2)` and apply created `élodie`. Fixed in `1ca57be2`.
- **Verify:** `grep -n "resolve_borrower" app/services/archive_apply.py`
  finds the call. `tests/test_archive_borrow_links.py::test_the_preview_claims_rows_as_apply_does_across_ascii_case_twins`
  and `test_the_preview_folds_ascii_only_as_apply_does` pin it.
- **The same holds for JS and for series names.** JavaScript's
  `toLowerCase()` folds `É` like Python's `lower()`, so a client label that
  predicts a NOCASE match (`seriesCard.mergeTarget`) folds with
  `replace(/[A-Z]/g, …)` after `trim()`. Series identity is
  `app/services/series_names.py` (`key()`, `MATCH_SQL`, `JOIN_SQL`): TRIM of
  spaces plus ASCII NOCASE; compare series names only through it. Evidence:
  #272, plan-triage gemini-R2, `2c103491`, `4d15ef57` (2026-12-06).
- **And for the CSV import's location cache.** `RowLocations` keyed on
  `casefold()`, so `Straße` after `Strasse` reused the first location's id
  while `find_by_path` (NOCASE) keeps them apart. It now keys on the stripped
  name and lets the database decide on a miss (`e713567d`, 2026-12-12;
  `tests/test_csv_roundtrip.py::test_location_cache_respects_two_existing_paths`).
- **Status:** documented.

## G195 — When a page renders free text a user typed, up to a length limit

- **Rule:** give the element a wrap rule that breaks a single word as long as
  the limit (`wrap-anywhere`). Pin it with an E2E test that renders an unbroken
  value at the maximum length and asserts
  `document.documentElement.scrollWidth <= clientWidth` at 390 px and 1280 px.
- **Why:** a `maxlength` limits characters, not width. `whitespace-pre-line`
  keeps the user's line breaks but still lets one long unbroken word run off
  the page. A unit test cannot see layout, and G43's seam arithmetic does not
  apply to a word with no break points.
- **Evidence:** households-borrow-requests diff review codex-B2 (2026-12-03).
  A valid 500-character note made a 390 px page scroll 5353 px. Fixed in `1ca57be2`.
- **Clamping it (2026-12-11):** never put `block` beside `line-clamp-N`.
  `line-clamp-N` sets `display: -webkit-box`, `.block` comes later in `app.css`
  and wins, and the clamp silently does nothing. The wrap-up's cover titles had
  this. Measure the rendered lines, not the class list, and assert the exact
  number for a text that must fill the clamp. A clamped box hides its overflow,
  so a width check, or `lines <= 4`, also passes when the text stops wrapping
  and shows one cut line (`reading-life-recap` diff review codex M2):
  `tests/e2e/test_wrapup.py::test_wrapup_closer_look_holds_its_width_with_unbroken_text`.
- **Verify:** `grep -c wrap-anywhere app/templates/borrow_requests.html app/templates/borrowing.html`.
  `tests/e2e/test_borrow_requests.py::test_an_unbroken_500_character_note_and_reply_never_widen_the_page`.
- **Status:** documented.

## G196 — When a notification about an item goes to someone other than the actor

- **Rule:** read every field the message carries under the recipient's
  visibility, not the actor's. If the recipient may be a viewer, add
  `visibility <> 'private'` to the read, or do it inside
  `household.public_scope()`. When the read finds nothing, send the generic
  fallback ("an item").
- **Why:** `temp._scope.sees_private` belongs to the connection that runs the
  write (G187), and an owner's or member's connection sees private items. A
  stale form can still finish an authorized action after the item was hidden
  and renamed. The message then carries data the recipient can no longer see.
- **Evidence:** households-borrow-requests diff review codex-B3, claude-m1 and
  gemini-F1 (2026-12-03). A decline sent the requester `SECRET TITLE —
  declined: no`. Fixed in `1ca57be2`.
- **Verify:** `grep -n "SELECT title FROM items_live" app/services/borrow_requests.py`
  shows the visibility predicate.
  `tests/test_borrow_request_notify.py::TestDecision::test_a_decline_never_carries_a_title_made_private_since`.
- **Status:** documented.

## G197 — When an invariant says a name match must never reach some row

- **Rule:** grep every path that finds or creates that row by name, the
  hand-typed routes included, and fix them together. `INSERT OR IGNORE … (name, …)`
  is a name match that reports success. Mark the protected row wherever a
  person picks it from a list.
- **Why:** the plan review found the archive import's name match against an
  account-linked borrower and fixed it. `POST /api/borrowers` had the same
  shape: adding "Vic" for a neighbour was a silent no-op when the account's
  borrower was already "Vic", so the neighbour's loan then showed on the
  account's Borrowing page.
- **Evidence:** households-borrow-requests diff review claude-m2 (2026-12-03).
  Fixed in `1ca57be2` with the suffix walk in `create_borrower` and the
  "(Shelf account)" label in the lend selects.
- **Verify:** `tests/test_checkouts.py::TestBorrowers::test_a_name_held_by_an_account_linked_borrower_takes_the_suffix`.
- **Status:** documented.

## G198 — When a test needs a library to build a fixture (an image, a document)

- **Rule:** import only what `requirements.txt` or `requirements-dev.txt`
  lists. Build an image with the stdlib (`struct` + `zlib` make a valid PNG)
  or with raw magic bytes, as `tests/test_cover_store.py` does. Never import
  Pillow.
- **Why:** the dev machine has packages the locks do not, so `make test` and
  every local gate pass while CI fails at import. A helper that imported
  Pillow passed every local run for the 0.106.0 batch, then failed public CI
  on the sync commit, after the push.
- **Evidence:** CI run 47346325120 on the 0.106.0 sync commit
  (`ModuleNotFoundError: No module named 'PIL'`). Fixed in `24736119`.
- **Verify:** run the unit suite in a fresh venv built only from
  `requirements.txt` + `requirements-dev.txt`.
- **Status:** documented.

## G199 — When a `FileResponse`'s background task is the only thing that deletes its file

- **Rule:** never rely on `BackgroundTask(path.unlink)` to remove a temp file a
  response streams. Unlink in a `try`/`finally` around the send, as the archive
  export and the database backup do (`SelfRemovingFileResponse` in
  `app/file_response.py`), and
  keep a sweep of old files of that name pattern (`archive_tmp.sweep_stray`,
  `backup_tmp.sweep_stray`) for process death.
- **Never sweep on the name the user downloads.** Some will copy that file into
  the data directory, and the sweep would delete a real backup. Give the temp
  file a prefix of its own.
- **Why:** Starlette runs a response's `background` only after the body is sent
  in full. A `FileResponse` answering an unsatisfiable `Range` with 416 (or 400)
  returns before reaching it, and a client that disconnects mid-send raises out
  of the send. Either way the file stays on disk. A fixed file name used to cap
  the leak at one file; a per-request name does not.
- **Evidence:** `tests/test_archive.py::TestArchiveTempFilesDoNotOutliveTheRequest::test_a_refused_range_leaves_no_file`
  (Range `bytes=999999999-` answers 416; zero files after it, red without the
  `finally`), Starlette 1.10 `responses.py:378-384` vs `:412-413`; plan
  `archive-staging-per-library`, `ee99e83b` and diff-review C2, 2026-12-04.
- **Verify:** `grep -rn "BackgroundTask(.*unlink" app/` returns nothing; a
  streamed temp file is unlinked in a `finally` around its send.
- **Status:** documented.

## G200 — When a test seeds rows for a second library with `_insert_item`

- **Rule:** pass `household_id=` explicitly. `tests/conftest.py::_insert_item`
  writes `items` with a raw `INSERT` and does not read the connection's scope,
  so without the keyword every row lands in library 1, even inside
  `household_scope(2)`.
- **Why:** the row is silently in the wrong library. A test that checks
  isolation between libraries can then pass or fail for the wrong reason: both
  "libraries" hold the same rows, or the one under test holds none.
- **Evidence:** T2 of plan `archive-staging-per-library` (`18fa9259`,
  2026-12-04): a shared scratch library collected both archives' titles until
  each seed passed `household_id=`.
- **Verify:** `grep -n "household" tests/conftest.py` in `_insert_item`'s body —
  still nothing means this entry stands.
- **Status:** documented. Lint candidate: a test that enters
  `household_scope(` and calls `_insert_item(` without `household_id=`.

## G201 — When JS inserts a scan card with `insertAdjacentHTML`

- **Rule:** call `syncDefaultTags()` and `syncDefaultReadingStatus()` (app.js)
  right after `htmx.process(...)`. The camera paths in `scan.js` and
  `shelf-fill.js` already do; any new insertion path must too.
- **Why:** both syncs run on `htmx:afterSwap`, and `insertAdjacentHTML` fires
  no htmx event. A card inserted that way keeps empty `.tags-sync` /
  `.reading-status-sync` inputs, so a pick from it (board-game or music
  choice) silently drops the session's default tags. Typed scans swap through
  htmx and were fine, so only camera scans lost them.
- **Evidence:** plan `issue-251-scan-musicbrainz` triage codex-R2, fixed in
  `e43ef14a` (2026-12-05); the board-game choice card had carried the gap
  since it shipped.
- **Verify:** `grep -n "insertAdjacentHTML" static/js/*.js` — every hit that
  inserts a scan card is followed by both sync calls.
- **Status:** documented. Lint candidate: `insertAdjacentHTML` in a scan
  script without `syncDefaultTags` within the next few lines.

## G202 — A new viewer GET with a path parameter that is not an id

- **Rule:** add it to `UNWALKED` in `tests/test_item_visibility_surfaces.py`
  with a reason, and walk it by hand with a concrete row in `SURFACES`. Never
  add its parameter to `ITEM_PARAMS` or `CONTAINER_PARAMS`: those sets are
  shared by every route, and `/covers/{name}` already uses `name`.
- **Why:** `test_every_keyed_get_is_walked_or_named` asserts every keyed
  viewer GET is either walked by an id set or named in `UNWALKED`. A
  `SURFACES` row alone does not satisfy it. Widening a param set to make it
  pass silently starts walking unrelated routes with item ids.
- **Evidence:** plan `series-detail-page` T5, `32e95e63` (2026-12-05). The
  triage brief said an `UNWALKED` row was wrong; the census test needed it.
- **Verify:** `grep -n "UNWALKED = {" -A12 tests/test_item_visibility_surfaces.py`
  — every non-id keyed GET has a row with a reason.
- **Status:** enforced by the census test; documented for the right fix.

## G203 — A test that pins a migration entry by number

- **Rule:** select the entries it checks with an exact range
  (`109 <= v <= 110`, `v == 111`), never an open bound (`v >= 109`).
- **Why:** `MIGRATIONS` is append-only, so an open-bound test goes red on the
  next plan's migration, in a file that plan never touched.
- **Evidence:** `tests/test_share_links_migration.py` broke when migration 111
  landed; bounded in `64b63096` (2026-12-05).
- **Verify:** `grep -nE "v >= [0-9]+" tests/test_*migration*.py` is empty.
- **Status:** documented. Lint candidate: the grep above in `make check-tests`.

## G211 — When an importer maps a source status to a non-finished reading state

- **Rule:** check every date column the normaliser emits beside the status
  (`last_date_read`, `completed`, `date_read`) and drop `date_finished` for
  `dnf` and `paused`. Adding a key to `_STORYGRAPH_STATUS` / `_LIBIB_STATUS`
  is not a one-line change. Keep the guard to the new state: rows with any
  other status kept their date before, and narrowing them is a separate
  behaviour change.
- **Why:** StoryGraph exports `Last Date Read` on `did-not-finish` rows (the
  day reading stopped), and Libib fills `completed` on Abandoned. Passed
  through, it renders `Finished: <date>` under **Did not finish** and reaches
  any query that tests `date_finished IS NOT NULL` without the status.
- **Evidence:** `feat/reading-life-dnf-paused`, 2026-12-07 — diff review
  gemini F1; fixed in `fcf204e1`. The branch's own CSV round-trip row carried
  `2023-02-20` on a `did-not-finish` row and never asserted the date. A first
  fix guarded on `status == "read"` and had to edit two older Libib tests —
  the sign it had widened.
- **Verify:** `python -c "from app.services.reading_imports import normalize_storygraph; assert normalize_storygraph({'title':'X','read_status':'did-not-finish','last_date_read':'2023/02/20'})['date_finished'] is None"`
- **Status:** documented.

## G212 — When an htmx reply swaps out-of-band from a button that an earlier reply detached

- **Rule:** do not rely on `hx-swap-oob` targets resolving from a request
  whose source element may already be gone. Two in-flight requests from rows
  of one list, where the first reply re-renders the list out-of-band, leave
  the second reply resolving its OOB ids inside the detached subtree: nothing
  swaps, with no error. Serialise such buttons page-wide (`hx-sync` on a
  container that survives the swap) or re-render from a stable trigger.
- **Why:** htmx resolves OOB targets against `getRootNode()` of the request's
  context element. For a detached element that is the detached subtree, not
  the document.
- **Third instance (2026-12-09, deferred here):** reading-life-journal's item-page
  timeline — two entry deletes in flight together leave a deleted entry and a
  stale (over-stated) confirm count on screen; the database is right and the ghost
  entry answers 404. Diff-review codex-D2; same structural remedy as above.
- **Evidence:** `feat/defect-sweep-2026-12`, 2026-12-07 — plan-review codex
  R6, mechanism confirmed in the vendored htmx; deferred, not fixed. The
  gone-list Release (`fragments/gift_gone_row.html`, `1ad4657a`) re-renders
  both gift sections OOB, so two Releases clicked before the first reply
  lands show this: both commit, the second leaves the page stale until a
  reload.
  The diff review found a second instance (codex D3): a gone-list Release's
  OOB swap of `#gift-live-section` detaches a concurrent live Claim's
  `#gift-<id>` target, so the claim commits and the row still reads
  Unclaimed. Shelf Fill's picker GET loses its `#shelf-fill-summary` target
  the same way (codex D2, plan-review R5).
- **The same trap without `oob`: several request sources that replace one
  target (2026-12-11).** htmx resolves `hx-target` when it sends the request,
  and `outerHTML` does nothing when that element has since left the page. Two
  different buttons that each carry `hx-sync="this:drop"` have separate request
  slots, so both writes commit and the page shows only the first answer. Put
  one sync element around them, outside what is swapped, and sync every source
  on it. A block that also refreshes on a background event (`reads-changed`)
  keeps its listening root mounted, swaps `innerHTML`, and uses
  `hx-sync="this:queue last"`: htmx drops a queued request whose element has
  left the page. Answer 200 with an empty body, not 204, to empty it. Models:
  `#up-next-actions` in `app/templates/up_next.html` and
  `fragments/up_next_root.html`. Pinned by `tests/e2e/test_up_next.py`
  (`test_second_remove_during_a_held_remove_is_dropped`,
  `test_held_refresh_then_reading_then_paused_shows_add`); found by the plan
  review of `reading-life-up-next`, fixed in `3eef8b47` and `ec13594c`.
  `fragments/journal_timeline.html` still listens on an element its own answer
  replaces.
- **Verify:** `grep -n 'hx-swap="none"' app/templates/fragments/gift_gone_row.html`
  — while it matches with no page-wide `hx-sync`, the trap is live there.
- **Status:** documented; open on the gift page.

## G213 — When a table is keyed on an exact name but every read TRIM-matches it

- **Rule:** a write to such a table must first fold rows whose `TRIM(name)`
  equals the clean name into one row, inside the write's own transaction.
  An `INSERT … ON CONFLICT(name)` alone writes a second row beside a legacy
  padded one, and the TRIM read then picks either.
- **Why:** `series_meta`'s key does not trim, but `_MATCH_META` reads with
  TRIM plus NOCASE. Before 0.114.0 a card could post `' Dune Saga '`.
- **Evidence:** `feat/defect-sweep-2026-12`, 2026-12-07 — #280, fixed in
  `e8a792b9` (`_fold_padded_meta`, called by the three upserts and by rename
  before its destination read). One writer is still outside it:
  `app/services/archive_apply.py:_merge_series` matches `name = ? COLLATE
  NOCASE` with no TRIM.
- **Verify:** `grep -n '_fold_padded_meta(db' app/routers/series.py` shows the
  definition and four call sites (five lines).
- **Status:** documented; `archive_apply._merge_series` is the open sibling.

## G214 — When adding a personal column that holds an id in someone's external account

- **Rule:** decide at once whether the portable archive may carry it. An id
  that means something only under one provider account (a Hardcover
  user-book id) must not travel: add it to `archive_export`'s null-out and to
  `archive_plan._NOT_IMPORTED`, so old archives are ignored too.
- **Why:** the archive derives its personal columns from
  `PERSONAL_ITEM_COLUMNS`, so a new column travels by default. The importer's
  token may belong to another account, and the next push then updates a row
  in a library it does not own.
- **Evidence:** `feat/hardcover-account-integrity`, 2026-12-07 — plan-review
  codex R1; fixed in `5b524687` (Dan chose to strip, not carry the account id).
- **Verify:** `grep -n '_NOT_IMPORTED = ' app/services/archive_plan.py` lists
  every provider-account id column in `PERSONAL_ITEM_COLUMNS`.
- **Status:** documented.

## G215 — When a new route's path parameter is an external provider's id, not a household row

- **Rule:** classify the route in `tests/test_household_isolation.py` in the
  same task: a path parameter outside `PARAM_KIND` fails
  `test_every_route_is_classified`, and `_fill` raises `KeyError` on it. An id
  that names a record at a provider (a TMDb series id) has no household to
  isolate, so the route goes in `NOT_WALKED` with a one-line reason — it is
  never added to `PARAM_KIND`, which would make the walker invent a row for it.
- **Why:** the census is written for row ids (`RowId` path params are almost
  always household rows), so a correct provider-id route reads as an
  unclassified hole and turns the gate red after the code is done.
- **Evidence:** `feat/tmdb-tv-and-identity`, 2026-12-08 — plan-review codex R4;
  `GET /api/dvds/tv/{tv_id}/seasons` added to `NOT_WALKED` in `2fcca2cb`.
- **Verify:** `grep -n "dvds/tv/{tv_id}/seasons" tests/test_household_isolation.py`
- **Status:** documented.

## G216 — When an E2E test types into an input whose htmx trigger is `keyup`

- **Rule:** type with `locator.press_sequentially(...)`, not `page.fill(...)`.
  `fill` sets the value and fires `input`, but no `keyup`, so a debounced
  `hx-trigger="keyup changed delay:…"` search never sends and the test times
  out waiting for results that were never asked for.
- **Why:** the failure reads as a slow or broken route, not as a test that
  never triggered it.
- **Evidence:** `feat/tmdb-tv-and-identity` T8 `ad5e25b8`
  (`tests/e2e/test_scan_film.py::test_catalog_seasons_expand_and_add`, the DVD
  title search); the same pattern in `tests/e2e/test_busy_controls.py:143`.
- **Verify:** `grep -rn "press_sequentially" tests/e2e/test_scan_film.py`
- **Status:** documented. Lint candidate: flag `.fill(` on a selector whose
  template element carries a `keyup` trigger.

## G217 — When a set-based write must react to a value *changing*

- **Rule:** a funnel that writes with one set-based statement (`INSERT … SELECT
  … ON CONFLICT DO UPDATE`, an `UPDATE … WHERE <caller's clause>`) cannot tell
  you the value it overwrote. When the follow-on behaviour is keyed on a
  *change* (status moved, flag flipped), take a before-snapshot with the same
  `WHERE` and the same household predicate **before** the write, and key on
  `before != after`. Keying on the after-state alone cannot tell "pressed twice"
  from "set". Gate the snapshot on the written columns, so unrelated writes pay
  nothing.
- **Why:** `item_write._write_personal` serves every status writer (toggle, edit
  form, bulk, importers, Hardcover) through one upsert. The read hook
  (`reading.reconcile`) needed "did the status change", and nothing on the write
  path ever read the old status.
- **Evidence:** plan `reading-life-reads` T2, `2928a7fc`, 2026-12-08 — the
  snapshot in `_write_personal`; mutation "key on the after-status alone" turned
  `test_read_written_twice_is_one_read` red.
- **Verify:** `grep -n "before = None" app/services/item_write.py` shows the
  snapshot ahead of the upsert, and
  `python -m pytest tests/test_reading_reconcile.py -q -k twice` passes.
- **Status:** documented.

## G218 — When you retire a table that `MIGRATION_TABLES` creates

- **Rule:** removing a table from `MIGRATION_TABLES` breaks every fresh install
  on the old numbered entries that still `ALTER` or index it (`no such table`).
  Retire it in three parts: (1) list it in `database.RETIRED_TABLES` with the
  retiring entry's number, so `_is_benign_migration_error` forgives `no such
  table: <name>` only for *earlier* entries (a typo, or a later entry naming it,
  stays fatal); (2) give the Python step a `copy_edit = (CREATE_TEXT, MARKER)`
  whose marker is a non-empty `--` line of its own (G193) left where the CREATE
  stood, so `bootstrap_sql_before(<n)` can put the CREATE back for legacy
  fixtures; (3) drop with `DROP TABLE` inside the step, never a hand rebuild
  (G178).
- **Why:** fresh installs run `MIGRATION_TABLES` first and then mark every
  numbered entry applied, replaying the benign ones; an `ALTER TABLE` on a
  retired name is the first thing to fail, and only on a fresh install, which
  upgrade tests never exercise.
- **Evidence:** plan `reading-life-reads` T9, `b36255c4`, 2026-12-09 —
  `reading_log` retired by entry 119; mutation "remove the forgiveness" failed
  the autouse boot of every test. `bootstrap_sql_before`'s old `new in sql`
  check was vacuous for an empty marker and now asserts `sql.count(new) == 1`.
- **Verify:** `python -m pytest tests/test_retire_reading_log_migration.py -q`
  passes, and `python -c "from app.database import RETIRED_TABLES; print(RETIRED_TABLES)"`
  lists every retired table.
- **Status:** documented. Lint candidate: a table named in a numbered entry but
  absent from both `MIGRATION_TABLES` and `RETIRED_TABLES`.

## G219 — When a Playwright test asks whether an `<option>` is disabled

- **Rule:** read `option.evaluate("el => el.disabled")`, never
  `locator.is_disabled()`, for an `<option>` disabled natively or through an
  Alpine `:disabled` binding.
- **Why:** Playwright's `is_disabled()` reported a disabled `<option>` as
  enabled, so an assertion that the minute unit is unavailable passed on a
  dialog that offered it. The DOM property is the truth the browser uses.
- **Evidence:** reading-life-journal T9 (`ec30d00f`) and T10 (`f6228fdd`),
  2026-12-09 — the home Update dialog's unit options.
- **Verify:** `grep -rn "is_disabled" tests/e2e/ | grep -i option` returns
  nothing.
- **Status:** active. Lint candidate (the grep above).

## G220 — When a scoped set delete meets an `ON DELETE RESTRICT` self-reference

- **Rule:** inside the caller's `BEGIN IMMEDIATE`, run
  `PRAGMA defer_foreign_keys = ON` before deleting a whole self-referencing set
  (`locations.parent_id … ON DELETE RESTRICT`). Keep foreign keys on, so a
  reference that survives the sweep still fails at commit. Do not null the
  self-references first: that breaks on a future `NOT NULL` self-reference.
- **Why:** with immediate enforcement, deleting a parent before its child
  fails the statement with `FOREIGN KEY constraint failed`. Deferral checks the
  whole sweep once, at commit, and SQLite defers a `RESTRICT` edge too. The
  pragma resets when the transaction ends. The #292 impl plan first claimed
  the opposite; plan review caught it.
- **Evidence:** #292 `membership.delete_household` (`258ef174`, 2026-12-10).
  Mutation: dropping the pragma turns `tests/test_library_delete.py`'s
  each-table pin red with `IntegrityError` (SQLite 3.50.2).
- **Verify:** `grep -n "defer_foreign_keys" app/services/membership.py`
  returns the line in `delete_household`.
- **Status:** active.

## G221 — When a SQL statement builds its table name from a variable

- **Rule:** an f-string table name (`f"DELETE FROM {_ident(t)} …"`) is
  invisible to `make check-deleted` (`scripts/check_items_live.py` matches
  `DELETE\s+FROM\s+(\w+)`, and `{…}` is not `\w`) and to
  `tests/test_item_write.py`'s `DELETE FROM items` pin. So the statement must
  carry the household-scope predicate by hand, a test must prove it, and the
  table set must exclude `items` explicitly (`membership._NOT_SWEPT`).
- **Why:** the lints read literals. A computed statement passes both for the
  wrong reason, including a fourth item delete the pin exists to stop. The
  reverse also holds: a docstring that quotes the item hard-delete statement
  trips the pin, because docstrings are not stripped like `#` comments.
- **Evidence:** #292 `membership.tenant_tables` / `delete_household`
  (`258ef174`, 2026-12-10); T2's derived-set and each-table pins.
- **Verify:** `grep -n "_NOT_SWEPT" app/services/membership.py` shows
  `frozenset({"items"})`.
- **Status:** active.

## G222 — When a route renders the scan card's `duplicate` or `promoted` status

- **Rule:** build it through `items_common._duplicate_card`, never a
  hand-written `scan_result.html` context. The helper reads `owned` and
  `on_wishlist` itself, on its own connection, so call it after your
  `get_db()` block has closed (G112). Pass the scan-log arguments your route
  logs today (G77), `extra=` for any added context, and a lookup key only
  when the card should show "Also in".
- **Why:** the card offers **+ Another copy** only when `owned` is true, and
  fails closed. A hand-built context has no `owned`, so its owned duplicates
  silently lose the button. Thirteen builders had drifted apart before this
  plan routed every one through the helper.
- **Evidence:** `feat/defect-sweep-2026-12b` T1 `b5501a35` (seven hand-built
  sites routed), T2 `238ea6be` (template gate + `scan_copy` refusal).
  `tests/test_scan_copy_owned.py` drives every family.
- **Verify:** `grep -rn '"status": "duplicate"' app/routers/` prints nothing.
- **Status:** documented. Lint candidate: the Verify line.

## G223 — When a TestClient stub must write as a rival during a route's await

- **Rule:** open the rival's connection with `get_db()` (under the right
  `household_scope`) **inside the stub**. Never write through the test's
  `db` fixture there.
- **Why:** the `db` fixture's `sqlite3` connection is bound to the test
  thread. The route's await runs the stub on TestClient's portal thread, so a
  write through `db` raises `sqlite3.ProgrammingError`. The test then
  measures that error, not the race it was written for.
- **Evidence:** caught at plan review (codex-R3) for
  `feat/defect-sweep-2026-12b` T4 `6f63c472`
  (`tests/test_cover_review_concurrent.py`). The same trap is noted at
  `tests/test_scan_upc_enrichment.py:749–758`.
- **Verify:** `grep -n "get_db" tests/test_cover_review_concurrent.py`

## G224 — When an E2E test attaches its own `console`/`pageerror`/response listeners

- **Rule:** the page guard's environment retry (`_install_guarded_goto`,
  `tests/e2e/conftest.py`) truncates only the guard's own recorder lists
  (`_RECORDER_ATTRS`) before it re-loads a page. A test's private collector
  keeps the discarded load's errors, so that test still fails on an
  environment fault that the retry repaired. Read the guard's lists
  (`attach_page_guard`'s attributes) instead of adding a collector, or add the
  new list to `_RECORDER_ATTRS` when the guard should own it.
- **Why:** G168's assertions moved into private collectors in a few tests
  before the retry existed. Those tests are not made worse by the retry, but
  they do not benefit from it.
- **Evidence:** plan review codex-R3 for `feat/e2e-network-changed-retry`
  (T1 `e4d1154b`), deferred. Affected: `tests/e2e/test_account_page.py:25-51`,
  `tests/e2e/test_librarything.py:12-29`, `tests/e2e/test_proxy_auth.py:75-126`.
  Revisit trigger: an `E2E environment retries` line names one of these tests
  and is followed by its failure.
- **Gap (deferred, codex-M2):** the retry counts any static failure that
  arrives during a `goto`, without asking which document issued it. A
  previous page's `/static/` request that fails mid-`goto` can retry the next
  page. Revisit trigger: a retry line whose failed URL is not an asset of the
  page it names.
- **Verify:** `grep -n "_RECORDER_ATTRS" tests/e2e/conftest.py`
- **Status:** documented.

## G225 — When a middleware lets a route render its own refusal

- **Rule:** the middleware still owns the refusal. It flags the request
  (`request.state.rate_limited`), calls the route, and checks the answer on
  the way out: any status but the refusal's own is discarded for the plain
  refusal, and the refusal page keeps no `Set-Cookie`. Each route checks the
  flag as its first statement, before any credential work.
- **Why:** a route that forgets the flag would sign someone in through a
  full bucket, and nothing would error. `AuthMiddleware` also adds cookies
  after the route returns (a sliding session refresh, a CSRF top-up), so a
  correct 429 page can still carry one.
- **Evidence:** plan `request-edge-limits` T3, `_guard_rate_limited` in
  `app/main.py` (`4023e49f`, 2026-12-10); its mutations (guard removed, cookie
  strip removed, each route's check removed) each turn
  `tests/test_rate_limited_sign_in.py` red.
- **Verify:** `grep -n "_guard_rate_limited" app/main.py` still matches.
- **Status:** documented.

## G226 — When a form writes a setting that belongs to one library

- **Rule:** the form sends the library it was drawn for in a hidden field, and
  the route asks `membership.is_current_member_library(db, posted)` under the
  write lock before it writes anything. It compares the library and reads the
  membership again. A missing or different value, or a reader who was removed
  after the request was admitted, writes nothing. Its answer offers no
  form, only a link to reload. Check the library before any other stale field.
- **Why:** the active library is one cookie that every tab shares. A tab left
  open on library A posts after another tab switched to B, and the write lands
  in B with no error. A value keyed by item or location id is safe, because
  the scoped view finds no row; a setting has no id to miss. `AuthMiddleware` now
  refuses the plain mismatch for every page that names its owner (G293). The
  route's own check is for a request that names none, and for a membership that
  ended after the request was admitted.
- **Evidence:** plan `reading-life-goals`, plan-review codex R1, fixed in
  `app/routers/reading_goals.py` (`bb1ca688`, 2026-12-11). Skipping the check
  turns 5 cases in `tests/test_reading_goals.py` red.
  The membership half: `defect-sweep-2026-12g` T4 (`e5286c37`, 2026-12-16).
- **Verify:** `grep -n "is_current_member_library(db" app/routers/reading_goals.py app/routers/saved_searches.py`
  matches four times.
- **Status:** documented.

## G227 — When a test expects text that names this year

- **Rule:** build the year from `date.today()` (or the route's `_today()` seam),
  in the seed and in the expected text. Never type the year.
- **Why:** it passes every gate until 1 January, then fails in a release that
  did not touch it.
- **Evidence:** plan `reading-life-goals` T5: the first draft of
  `tests/e2e/test_reading_goal.py` expected "books in 2026" ten times, and
  passed three runs (fixed before `2f4ec8cf`, 2026-12-11).
- **Verify:** `grep -n "date.today().year" tests/e2e/test_reading_goal.py`
  still matches.
- **Status:** documented. Lint candidate: the current year as a literal in an
  `expect(...)` call.

## G228 — When one page shows two numbers that must agree

- **Rule:** make `db.execute("BEGIN")` the first statement in the route's
  `with get_db()` block. It takes no write lock. All the page's reads then
  describe one moment.
- **Why:** `get_db()` opens no transaction for a bare `SELECT`, so each query
  sees the newest commit. A write between two of them gives a total that does
  not match its own list, and nothing errors.
- **Evidence:** `app/routers/gifts.py::_both_lists`, then `stats` and
  `stats_wrapup` in `app/routers/pages.py` (plan `reading-life-goals`,
  diff review codex B2, 2026-12-11). Without it, both cases of `TestOneSnapshot`
  in `tests/test_stats_dashboard.py` fail.
- **Not only numbers (2026-12-11):** two blocks of one page that read related
  state apart are the same trap. The item page read the status, then the Up
  Next queue, and could show **Reading** beside **Remove from Up Next**
  (`pages.item_detail`, `up_next.item_control`; `feat/reading-life-up-next`,
  diff review codex B2). When a plan adds a block to a page, check every page
  it lands on, not only the one the plan names.
- **A shared query helper cannot do it for its callers (2026-12-14):**
  `browse_query.page` reads a count and rows, and its docstring claimed one
  snapshot that nobody opened. Each caller opens it (`pages.browse`,
  `/api/search`, `/api/v1/items`; `0d96a5de`), so a fourth caller must too.
- **Verify:** `python -m pytest tests/test_stats_dashboard.py tests/test_up_next_routes.py tests/test_browse_query.py -k OneSnapshot -q`
- **Status:** documented.

## G229 — When a page with a period picker gains a dated fact

- **Rule:** check what sets the picker's first and last choice, as well as what
  fills the chosen period. Widen the picker by the new source, behind the same
  feature flag as the fact.
- **Why:** the two are separate queries. A period older than every row the
  picker knows renders correctly at its URL, but no choice in the menu leads
  there, and the menu shows no selected entry. A test that opens the URL
  directly passes.
- **The minimum of a text date (2026-12-11):** test that the value starts with
  four digits before `MIN` (`finishes.names_year`), because one imported
  ` c. 1999` sorts first and hides every real year. Print the year back with
  `{year:04d}`: an `int` drops the zero of `0999`, and the route refuses the
  menu's own value (diff review codex B1, B2).
- **Evidence:** `wrapups.earliest_year` read additions and finishes only, when
  the closer look began to show stops and journal entries, which can be
  backdated past both (plan `reading-life-recap`, plan review codex R1,
  2026-12-11; fixed in `231179f5` and `20d11b75`). That function is gone:
  `wrapups.filled_periods` now sets the picker, and `wrapups.period_options`
  lists only the years and months it returns, plus today's and the chosen one.
- **Verify:** `python -m pytest tests/test_wrapup_closer_look.py -k menu_reaches_back -q`
- **Status:** documented.

## G230 — When a stored date may be shorter than a day (`YYYY-MM`, `YYYY`)

- **Rule:** never render it in `<input type="date">`. A browser shows a
  month-only value there as empty and posts `""`, and the route turns `""`
  into None, so saving any other field erases the date. Render a text input
  carrying the stored value (`inputmode="numeric"`) whenever the value is not
  a full day, and let the route accept a value equal to the stored one
  unchanged. Compare a start with an end at the coarser of their precisions.
- **Why:** Hardcover reads arrive month- or year-precise
  (`finished_at_precision` 2/3) and are stored truncated, so the item edit
  form and the read editor both met such values for the first time.
- **Evidence:** Hardcover sync v2 plan-review R7 and codex-R3, built in
  `03525f32` (2026-12-11): `item_edit.html`'s two date fields,
  `fragments/reading_status.html`'s read editor, `items_reads._dates`.
- **Verify:** `python -m pytest tests/test_hardcover_push_callers.py -q -k "month_precise"`
- **Status:** documented. Lint candidate: a `type="date"` input whose value
  comes from a column some importer fills with a partial date.

## G231 — When an e2e test finds a filter value by its visible text

- **Rule:** never use `page.get_by_text("<name>")` for a value that is also an
  `<option>` in a `<select>` on the page — the locator also matches the
  option, which Playwright counts as hidden, so `expect(...).to_be_visible()`
  fails or a strict-mode lookup sees two elements. Scope it to the element
  you mean (the active-filter chip: `span.rounded-full`, a card, a row).
- **Why:** Browse renders each language both as a filter `<option>` and, once
  chosen, as a chip; a name-based lookup hits both.
- **Evidence:** book-languages T5 (`c1f525f8`, 2026-12-11):
  `test_browse_language_filter_separates_the_chinese_scripts` failed on
  `get_by_text("Chinese (Traditional)")` until scoped to the chip.
- **Verify:** `python -m pytest tests/e2e/test_browse.py -q -m e2e -k chinese_scripts`
- **Status:** documented. Lint candidate: `get_by_text(` in an e2e file that
  also selects an option with the same literal.

## G232 — When a CSV Update starts to write a field it used to skip, or a row starts to match by title

- **Rule:** round-trip two items that share the import's fallback key (title and
  author, no ISBN) through a real export and an Update import, and compare both
  stored values by id. Do it for two live items whose titles differ only in
  case, and for a trashed one beside a live one.
  **Then import the same file into an empty library, twice.** Each row must get
  its own item, and the second import must add none. Do both for the archive as
  well as the CSV.
  **Then make the same change in the projection** (`csv_pairs._written` or
  `archive_pairs._written`), or the second-run check compares the wrong thing.
- **Why:** two items can share all that a row without an ISBN is matched on. A
  match that takes the lowest id lets a row land on its twin, and a
  field that was ignored before now overwrites the twin's value in a file
  nobody edited. A single-item round trip cannot show it.
- **Evidence:** `d9196fc4` read the year from a full date, and an unedited
  export then replaced one audiobook's date with its twin's year (diff-review
  codex B1, 2026-12-13; fixed in `a70c1a31`).
  A trashed twin did the same to a live one until rows marked deleted were made
  to run last and never edit a match (`csv_import.rows_deleted_last`,
  `e3e1007f`, 2026-12-22). Two live twins landed on each other until
  `title_pairs` compared their details (2026-12-24).
  When a row with a refused ISBN began to match by title, an empty library
  merged it with its twin: the first row's new item answered to the second
  (diff-review codex B1, 2026-12-23; `7ef2a36f` closes an item to later rows).
  The archive let a deleted record edit a live twin while its own item was in
  Trash (codex B3; `07da8e8f`).
  The rule that protects a twin's year first covered full dates only, so
  converting stored dates to years (migration 145) would have removed it. It now
  covers any stored year, and only where the match is a guess
  (`Answer.keep_year`): one live item, and another with the title in Trash.
- **Verify:** `python -m pytest tests/test_same_title_random.py tests/test_same_title_csv.py tests/test_same_title_archive.py -q`
- **Status:** pinned by the random test, which compares what the pairing expected
  with what was stored.

## G233 — When you boot a copy of real data

- **Rule:** before the first boot, on the copy only, point `settings.notify_url`
  at a local catcher **and** run `DELETE FROM user_settings WHERE key =
  'notify_url'`. Commit, and check that no such row is left.
- **Why:** members can save a notification address of their own. The loan digest
  goes straight to the lender's address, and price alerts and release radar
  collect the personal addresses beside the server-wide one. The scheduled jobs
  first wake five minutes after the start, so a copy with only the server-wide
  address changed can message real people during a test.
- **Evidence:** plan review codex R1, 2026-12-13; `notify.notify_targets` and
  the loan job in `app/main.py`.
- **Verify:** `python -m pytest tests/test_household_loops.py -k each_lenders_digest -q`
- **Status:** documented.

## G234 — When a test imitates a browser without popover support

- **Rule:** delete `HTMLElement.prototype.showPopover`, remove the element's
  `popover` attribute, **and** make `matches(':popover-open')` throw. All three.
- **Why:** with only the method gone, this Chromium still knows the attribute
  and hides the element. No real browser does that, so the test fails on correct
  code. A browser that does not know popovers also throws on the selector, so
  without the third step a `:popover-open` test outside the `showPopover` check
  passes here and breaks there.
- **Evidence:** `02532c86` (2026-12-13, plan `toast-behind-open-dialog` T1), and
  its probe: method alone deleted, the toast stayed hidden.
- **Verify:** `python -m pytest tests/e2e/test_toast_layer.py -m e2e -k without_popovers -q`
- **Status:** documented.

## G235 — When code must inspect a database without changing it

- **Rule:** open the file with an ordinary connection and send only `SELECT`s.
  Not `mode=ro`, and not `get_db()`. And when the inspection decides whether
  Shelf may write at all, nothing may log through the `app` logger before it
  with `SQLiteHandler` attached, which includes a warning logged at import.
  **One exception:** a file that nobody writes, such as a saved copy, opens with
  `mode=ro&immutable=1` and leaves nothing beside it. `immutable` ignores a WAL
  or a journal, so check first that no side file is there
  (`_open_saved` in `app/services/db_restore.py`).
- **Why:** `mode=ro` cannot replay the rollback journal a crash leaves, so it
  raises `attempt to write a readonly database` on a healthy file, and it
  leaves `-wal` and `-shm` beside a cleanly closed WAL one. `get_db()` sets
  WAL, which rewrites the header. `SQLiteHandler` writes each record to
  `log_entries` in the same file.
- **Evidence:** `97289f26` (2026-12-13, plan `refuse-newer-database` T1). Each
  of the four mistakes was made on purpose, and a test failed for it.
- **Verify:** `python -m pytest tests/test_refuse_newer_database.py -q -k "byte_identical or hot or import"`
- **Status:** documented; pinned for startup only.

## G236 — When an e2e test drives time with `page.clock`

- **Rule:** stop the clock, do not only install it: `install()`, then
  `pause_at()`, and only then `run_for()`. To hold a timer that a page starts
  as it loads, stop the clock before the `goto`.
  - A number given to `pause_at` is **seconds**. `Date.now()` is milliseconds,
    so pass `Date.now() / 1000 + 5`.
  - The clock belongs to the browser context, so `run_for` on one tab moves
    every tab. Two tabs with timers due at the same instant then race. Open
    them a step apart, so that one step fires one timer.
  - It does not move a CSS transition. Read the end state with a retrying
    matcher such as `to_have_css`.
  - A page load under a stopped clock hangs the test, with no timeout. If the old
    code would load a page, abort navigation requests in a route, so that the
    test fails instead (`_answer` in `tests/e2e/test_logs.py`).
- **Why:** `install()` alone lets time run on. A test that "holds" a 1.5 s
  timer then passes on a fast machine, and fails or proves nothing on a slow
  one. Milliseconds in `pause_at` jump the page tens of thousands of years
  ahead, with no error.
- **Evidence:** `814b8ce4` and `2c7549c7` (2026-12-14, plan
  `defect-sweep-2026-12d` T4 and T6). The plan's probe passed milliseconds.
  The first draft of the early-leave test had only `install()`. The two-tab
  test fired both timers in one step: it passed two full suites, failed the
  release's, and failed 7 of 96 runs under load.
- **Verify:** `grep -rn "clock.install" tests/e2e/` — each hit has a `pause_at`
  before the first step that depends on time.
- **Status:** documented. A lint candidate: an e2e file with `clock.install`
  and no `pause_at`.

## G237 — When code moves or restores focus around an htmx request

- **Rule:** read `document.activeElement` **before** you disable a control, and
  trace every `htmx:afterRequest` listener that can call `focus()`, the
  delegated `data-after-request` actions included. Read failure from
  `xhr.status`, never from `detail.successful`.
- **Why:** disabling a button drops its focus to `<body>` at once, so a later
  read always says "not focused". On Scan and Shelf Fill `scan-queue.js` puts
  focus in the barcode field when a scan is submitted, when a scan card is
  answered, and when anything but the barcode form sends a change into the results
  list (a title **Add**, **Add by hand**, **Look up again**). A reply with a card does
  not move it. A new sender whose reply can bring a five-digit card also needs the
  empty-text baseline in `app.js`'s autofocus listener, or that card takes the focus
  in the middle of a code. After a failed answer only the
  five-digit field gets it back, never a button: a scan's Enter would press it (until 2026-12-22 `clear-scan-input` did). That is deliberate:
  a barcode scanner types into whatever has focus. htmx leaves `detail.successful` unset when a listener
  cancels the swap. And a control removed during its request gets
  `htmx:afterRequest` itself; `<body>` never hears it.
- **A new button on those two pages needs no focus rule of its own (2026-12-27).** A
  `keydown` listener on `document` in `scan-queue.js` moves the focus to the barcode
  field at the first letter or digit typed where nothing takes text. Keep what it
  leaves alone: text fields, `<select>`, anything editable, dialogs and the shortcut
  help, Ctrl, Meta and Alt, and small `s` and `b` (shortcuts in `app.js`). A new
  one-letter shortcut must be added to that list. A `<select>` of the barcode form is
  blurred after a pointer's choice; listen for its `change` on `document`, because
  Shelf Fill's pickers are tied to the form by `form="…"` and do not bubble through it.
- **To test `preventScroll`,** read `scrollY` right after a `keydown` dispatched by
  hand. A real key also puts a character in, and the browser then scrolls the field
  into view whatever the code did.
- **To act after the busy release (2026-12-14):** listen for the kebab-case
  `htmx:after-request` on `window`. htmx sends it only after
  `htmx:afterRequest` has finished its whole journey, and the busy handler
  enables the button on that first event. A refusal that answers 200 (G145)
  counts as a success there, so its own form must place the focus
  (`journalUpdate.refused`, `8b97950c`). Test with a target that was disabled:
  a text field is never disabled, so it passes with the wrong event.
- **Evidence:** `e72c5f01` (2026-12-14, plan `defect-sweep-2026-12d` T7);
  htmx 2.0.4. Reading focus after the disable turned three tests red.
  The catch: `ed878748`, `f73a2d54` (plan `scan-page-other-buttons`).
- **Verify:** `python -m pytest tests/e2e/test_busy_controls.py -q -m e2e -k "focus or barcode or keyboard"`
  and `python -m pytest tests/e2e/test_scan_without_click.py -q -m e2e`
- **Status:** documented; pinned for the busy handler, Scan and Shelf Fill.

## G238 — When one timestamp covers several runs

- **Rule:** decide which failures cancel the whole stamp, not only which one
  skips its own run. Test a success followed by the failure, then poll again
  and look at what was fetched.
- **Why:** `_hardcover_sync_pass` stamps a reader once one library succeeds. A
  later library that stopped because the account changed was logged correctly,
  but the stamp still put the new account off for a day or a week. A test with
  one library passes.
- **Evidence:** `eaf4fa5a` (2026-12-14), diff review codex B1. The pass now stops
  for that reader and writes no stamp.
- **Verify:** `python -m pytest tests/test_household_loops.py -q -k account_change`
- **Status:** documented; pinned for the Hardcover pass.

## G239 — When you change what the service worker caches, or what a page loads

- **Rule:** test the **first** page load after an upgrade, with the old
  release's worker in control. A file that a page outside Store needs fresh
  must come from an address no worker lists (`/static/live/…`). A fix in
  `sw.js` itself helps only from the next upgrade on.
- **Why:** the worker in control at that moment is the previous release's, and
  it cannot be edited. It answers its own list from its own cache, so the new
  page got the old stylesheet and scanner script. A second load hides the
  fault, and unit tests and `curl` never meet a worker.
- **Evidence:** 0.128.2, where notices took clicks in the wrong corner (diff
  review codex-B1, 2026-12-13). Fixed in `0cdaf144`; the browser test is
  `ec010da2` (2026-12-14).
- **Verify:** `python -m pytest tests/e2e/test_upgrade_first_load.py -q -m e2e`
- **Status:** documented; pinned by `TestPrecachedFilesOutsideStore` and the
  browser test.

## G240 — When code asks `detect_barcode_type` whether a code is an ISBN

- **Rule:** do not read `!= "isbn"` as "not an ISBN". Once
  `isbn_svc.canonical_isbn_pair` has accepted the number, treat the type as
  `"isbn"` for everything after it. `== "upc"` is safe to test.
  Give `canonical_isbn_pair` the code as typed, never `to_isbn13`'s output:
  that computes a fresh check digit for an ISBN-10, so a wrong one passes.
- **Why:** `detect_barcode_type` strips everything but digits, so an ISBN-10
  that ends in X has nine digits and answers `"unknown"`. The ISBN helpers keep
  the X and accept it. The scan route passed `"unknown"` on to media-type
  detection, which fell back to DVD, so a typed book was filed as a disc.
- **Evidence:** plan review codex-R1 for `feat/shelf-fill-shared-isbn`
  (2026-12-15), fixed in T2 `9e5c8124` (`app/routers/items.py`,
  `_scan_isbn_inner`). The check digit: diff review codex-B2, `41286723`. Pin:
  `tests/test_shelf_fill_036.py::TestSharedIsbnPicksTheShelfEdition`.
- **Verify:** the two readers still disagree (prints `unknown True`):

```bash
python -c "from app.services import isbn, upc; r='054792822X'; print(upc.detect_barcode_type(r), bool(isbn.canonical_isbn_pair(r)))"
```

- **Status:** documented. Retire if `detect_barcode_type` learns the X.

## G241 — When one dialog or form serves several items

- **Rule:** number each opening, record the number when the request starts
  (`htmx:before-request`), and compare the two before a reply swaps, moves
  focus or closes the dialog. An item id is not enough: the same item can be
  reopened. Cancel a stale refusal with `detail.shouldSwap = false` in
  `htmx:before-swap`. Let a stale **save** swap when it also carries
  out-of-band content, or that content is lost.
- **Why:** closing a `<dialog>` does not abort its request. `HX-Trigger` events
  fire **before** `htmx:beforeSwap`, so a handler such as `saved()` must check
  the number itself. A **failed** stale reply needs the check too: the busy
  handler in `app.js` puts focus back on the shared submit button, which by then
  belongs to the next draft.
- **Two actions that each reload the page** need one shared in-flight flag, and
  a test for both start orders (`bulkBusy` in `static/js/browse.js`).
- **Related, for a loop of `fetch()` calls:** an expired session is a 303 that
  `fetch` follows to the sign-in page's 200. Test `resp.redirected` before
  `resp.ok`, or the page counts it as a success.
- **Evidence:** plan `defect-sweep-2026-12f`, 2026-12-15: `36ee0a74` (Home's
  `journalUpdate`; found by the 12e diff review, codex-B3) and `5cc5e2e5`
  (Browse's `bulkDelete`).
- **Verify:** `python -m pytest tests/e2e/test_journal.py -q -m e2e -k late`
- **Status:** documented; pinned for Home's Update dialog.

## G276 — When code sends the next htmx request as soon as the last one ends

- **Rule:** advance on the XHR's `loadend` (attach it in `htmx:beforeSend`),
  never on `htmx:afterRequest`. To send a form's own htmx request with values
  captured earlier, replace `detail.parameters` in an `htmx:configRequest`
  listener **on the form**, so it runs before the listeners on `document`.
- **Why:** at `htmx:afterRequest` htmx still holds the element's request. A
  submit triggered there goes into htmx's own queue, which keeps only the last
  one by default, so a scan is lost with no error. `loadend` fires after a
  reply, a lost connection and an abort alike.
- **Evidence:** `static/js/scan-queue.js` (`b02970dc`, 2026-12-22, plan
  `lost-scans`); htmx 2.0.4.
- **Verify:** `python -m pytest tests/e2e/test_scan_queue.py -q -m e2e -n 4`
- **Status:** pinned for Scan and Shelf Fill by `tests/e2e/test_scan_queue.py`.

## G277 — When queued requests are retried beside an idempotency-key map

- **Rule:** keep the request key **on the queued scan**, chosen when the scan is
  made, not only in a map keyed by path, code and shelf. A scan that matches one
  already lost (a rescan) shares the lost one's key. Any other scan gets a new
  key, even for the same barcode. **Send again** always uses the scan's own key.
- **Why:** the map cannot tell a second copy from a retry. If the first of two
  quick scans fails after the server filed it, the second takes its pending key
  and is answered as a repeat, which clears the map. Send again then makes a new
  key, and the first copy is filed twice. The opposite fix, a new key for every
  scan, breaks the rescan that `shelf-fill.md` promises is recognised.
- **Evidence:** diff review of `lost-scans`, F1, 2026-12-22;
  `static/js/scan-queue.js` and `static/js/shelf-fill.js`.
- **Verify:** `python -m pytest tests/e2e/test_scan_queue.py -q -m e2e -k key`
- **Status:** pinned by the key tests in `tests/e2e/test_scan_queue.py`.

## G278 — When you drop `isbn` from values `validate_item_fields` has returned

- **Rule:** drop `isbn10` with it. Compare the ISBN with other rows only after
  validation, when it is in the 13-digit form that would be written.
- **Why:** validation fills in both columns whenever either is present, and the
  write funnel validates again. A leftover `isbn10` brings the ISBN back, and
  the write fails on the unique key as a 500. Checking before validation misses
  a value stored in its 10-digit or hyphenated form.
- **Evidence:** the duplicate merge's third-holder rule
  (`item_merge._drop_taken_identifiers`, `ed2b308d`, 2026-12-22), found by
  plan review and confirmed by a probe.
- **Verify:** `python -m pytest tests/test_item_merge.py -q`
- **Status:** pinned for the merge; documented for any other caller.

## G279 — When a sync stops clearing a column that is half of a unique key

- **Rule:** check for the collision with the value the row **will hold** after
  the write, not only the value the provider sent. If the sync still writes the
  key's other column, a kept value can now meet a twin.
- **Why:** `items` has `UNIQUE(household_id, isbn, media_type)`, and the
  Audiobookshelf sync always writes `media_type`. While it also cleared an ISBN
  that ABS did not send, a format change could not collide. Once the ISBN was
  kept, an audiobook that ABS turned into an eBook could land on another live
  item's slot. That raises `sqlite3.IntegrityError`, which the item arm does
  not catch, so **the whole sync aborts, on every run**.
- **Evidence:** `b0260f8b` (2026-12-22, plan `abs-sync-keeps-hand-edits` T1),
  found by the plan's recon and not named in its design. `held_isbn` in
  `audiobookshelf.sync` is the value to check.
  **Check every unique key the written column is in.** `media_type` is also in
  the one on `upc`, which this sync never writes, so a hand-entered barcode hit
  the same abort until `276a9025` (2026-12-23).
- **Verify:** `python -m pytest tests/test_abs_sync_keeps_values.py -q`.
  `test_a_format_change_onto_a_live_twin_is_skipped` there fails when the query
  uses `isbn` again.
- **Status:** documented and pinned by that file, for both keys.

## G280 — When SQL falls back from a `user_settings` value to an integer column

- **Rule:** wrap the whole `COALESCE` in `CAST(… AS INTEGER)` before you
  compare it with a number.
- **Why:** `user_settings.value` is text, and a column such as `users.managed`
  is an integer. A bare column gives the comparison its affinity, but an
  expression has none, so a stored `'1'` is never equal to `1`. Nothing errors:
  the default works, and a choice the person made is ignored.
- **Evidence:** `21f25e26` (2026-12-22, plan `shared-reading-sessions` T4).
  `_counts_for` in `app/services/shared_reads.py` is the shape to copy.
  Without the cast, 7 tests in four files fail.
- **Verify:** `python -m pytest tests/test_shared_reads.py -q`
- **Status:** pinned for `count_shared_reads`; documented for the next setting.

## G281 — When copying a database with sqlite3's `backup()`

- **Rule:** pass a `progress` callback that raises after a deadline while the
  status is `SQLITE_BUSY` or `SQLITE_LOCKED`, and open both connections with
  `timeout=0`. Use `_copy_database` in `app/services/db_restore.py`.
- **Why:** `backup()` retries a locked database for ever. On the event loop,
  a lock held across an `await` then hangs the whole server. With the default
  timeout, SQLite waits 5 seconds before each callback, so a short deadline
  overshoots. Never raise on `SQLITE_DONE`: the copy is already committed.
- **Evidence:** `46b82340` (2026-12-23, plan `restore-checks-backup-first` T3,
  gemini R1). A 0.3 s deadline aborted at 5.51 s with the default timeout and
  at 0.5 s with `timeout=0`.
- **Verify:** `python -m pytest tests/test_db_restore.py -q`
- **Status:** pinned for the restore; documented for the next copy.

## G282 — When a CSV test needs a field that only another format's normalizer emits

- **Rule:** wrap the format's entry in `reading_imports.NORMALIZERS` with
  `monkeypatch.setitem` and add the field to what it returns. A column in the
  test's file is not enough. First check which normalizers emit the field.
- **Why:** `import_row` reads the normalizer's output, not the file. A generic
  row with a `upc` column has no `norm["upc"]`, because only `normalize_libib`
  emits one. The row goes to the title match instead, and nothing errors. A test
  that expects "matched" then passes without touching the barcode arm.
- **Evidence:** `20cc5ed0` (2026-12-23). No normalizer emits a barcode beside a
  refused ISBN, so `test_a_barcode_decides_before_the_title` in
  `tests/test_csv_roundtrip.py` patches one in.
- **Verify:** `python -m pytest tests/test_csv_roundtrip.py -k barcode_decides -q`,
  and `grep -n '"upc":' app/services/reading_imports.py` shows a real value in
  `normalize_libib` only.
- **Status:** documented. Related: G31, on a fallback key that hides a new one.

## G283 — When SQL and Python must agree on trimmed text

- **Rule:** pass SQLite's `trim`/`ltrim` the characters to strip. With one
  argument they strip spaces only, while `str.strip()` and `\s` strip 29
  characters, tabs, line breaks and the nonbreaking space among them. Run one
  list of samples through both sides, with a nonbreaking space in it.
- **Why:** the two sides disagree on exactly the values nobody types on purpose.
  Nothing errors: a match is missed and an import adds a second item, or a
  migration leaves a row behind.
- **Evidence:** plan review codex R2, 2026-12-23: a date after a nonbreaking
  space would have stayed text although the API reads its year. Migration 145
  spells the list out. A stored title or ISBN padded with a tab was a second
  case: the imports now strip both sides in Python (`title_pairs.title_key`).
- **Verify:** `python -m pytest tests/test_publish_year_migration.py -k agree -q`
- **Status:** documented.

## G284 — When a browser test promises that a long message is shown in full

- **Rule:** compare the rendered text with the input before you measure
  overflow and height.
- **Why:** a shortened message still wraps and fits every box, so the geometry
  checks pass on it.
- **Evidence:** the Audiobookshelf sync details, 2026-12-23. With the line cut
  to 60 characters the ISBN was gone and the phone test stayed green.
- **Verify:** in `static/js/components-settings.js`, shorten `d.title` to 60
  characters in the ABS log push, then run
  `python -m pytest tests/e2e/test_settings_abs_sync_guard.py -q -m e2e -k sync_details_wrap`.
- **Status:** pinned for the sync details.

## G285 — When you keep a scrolled row clear of a fixed bar

- **Rule:** put `scroll-padding` on the scroller, not `scroll-margin` on the
  row, when the scroll is `scrollIntoView({block: 'nearest'})`.
- **Why:** Chromium does not scroll at all while the row's own box is inside
  the window, whatever its margin says. The row stays under the bar.
- **Evidence:** the Arrange page, 2026-12-23: at 1280x800 the focused
  **Move up** button sat at 51 px under a bar that ends at 57 px.
- **Verify:** `python -m pytest tests/e2e/test_location_order.py -q -m e2e`
- **Status:** pinned on the Arrange page. Only Chromium was checked.

## G286 — When a browser test checks that something is hidden or not there

- **Rule:** let the page paint before the check: wait two animation frames, or
  for something the same state change makes visible. Before "this row is not
  there", wait for a row that is.
- **Why:** Alpine shows an `x-show` element a frame after its state changes, and
  draws the Browse cards after the page has loaded. A "still hidden" or "is
  missing" check that runs at once passes on the fault it is there for.
- **Evidence:** Photo Intake, 2026-12-23: the first version of the late-add
  test passed on the old code, which did show the wrong panel. The delete test,
  2026-12-24: a rewrite looked for the missing card on Browse before the page
  had drawn any, and passed while delete did nothing.
- **Verify:** `python -m pytest tests/e2e/test_intake.py -q -m e2e`
- **Status:** pinned there by `_expect_photo_b_untouched`.

## G287 — When a successful write reloads an editable page

- **Rule:** draw the result on the page when the answer holds enough to do it.
  Where a reload must stay, clear the busy state before calling it. Test the
  time between the answer and the new page: hold the next page load, use the
  old page, and let the load both finish and be stopped.
- **Why:** the old page stays usable until the new one arrives. An edit made
  then is lost, and a busy flag that was meant to go with the page stays set
  when the load is stopped, so its buttons do nothing.
- **Evidence:** the Arrange page's automatic sort, 2026-12-23 (diff review
  codex-B1). A move made during the reload was announced and then lost, and
  with the reload stopped **Save order** stayed dead.
- **Where a press during the reload would be cut off, keep the busy state and
  clear it after a while instead** (Browse's bulk bar, `reloadAfterBulk`: 10
  seconds, 2026-12-29). Before clearing it, end the load with `window.stop()`,
  because a slow load is still out and would cut off the next request. Then take
  back what was stored for the new page and show its message here: a record left
  behind selected the items again on a later visit (diff review codex-B1, B4).
  What the old page still holds must fit what was saved, so set the new
  selection before the reload too.
- **Stop the load in a test with a 204**: `page.route(url, lambda r:
  r.fulfill(status=204))`. `page.evaluate("window.stop()")` hangs, because
  Playwright's `evaluate` waits while a main-frame load is pending.
- **Verify:** the sort now reloads only when a copy came or went elsewhere. In
  `static/js/location-order.js`, delete the `setBusy(false);` just above
  `window.location.reload();`, then run
  `python -m pytest tests/e2e/test_location_order.py -q -m e2e -k reloads_when_a_copy_has_gone`:
  it fails, because the test stops the reload and finds the buttons still
  disabled. `-k without_a_page_load` pins the ordinary sort.
- **Status:** pinned on the Arrange page. Other pages were not checked.

## G288 — When a browser test promises keyboard access

- **Rule:** start outside the new controls and reach them with Tab before you
  press them. Check which element has the focus after each key.
- **Why:** a button with `tabindex="-1"` accepts `.focus()` and Enter from a
  test, while Tab skips it for a person.
- **Evidence:** the Arrange page, 2026-12-23 (diff review codex-M1). Both
  keyboard tests passed with every Move button out of the Tab order.
- **Verify:** add `tabindex="-1"` to the button in the `move_button` macro in
  `app/templates/location_order.html`, then run
  `python -m pytest tests/e2e/test_location_order.py -q -m e2e -k keyboard_alone`:
  it fails at the first Tab that should reach a Move button.
- **Status:** pinned on the Arrange page.

## G289 — When a test sends a JSON null with HTTPX

- **Rule:** write `content=b"null"` with an `application/json` content type.
  `json=None` sends an empty body. Give the empty body its own case.
- **Why:** an empty body fails to parse, so the test takes the parse-error
  branch and never reaches the code that handles a parsed `None`. It passes,
  and its name claims a case it does not cover.
- **Evidence:** `a46453f9` (2026-12-23, plan `odd-provider-answers`, diff review
  codex M2). All 27 envelope cases stayed green while the Ollama reader was
  changed to answer "no books" for a real `null`.
- **Verify:** `python -c 'import httpx; assert httpx.Response(200, json=None).content == b""; assert httpx.Response(200, content=b"null").json() is None'`
- **Status:** documented. Related: G31.

## G290 — When reading a provider's error body

- **Rule:** give the HTTP client a response hook that sets
  `response.encoding = "utf-8"` before anything reads `response.text`. In
  `app/services/vision.py` that hook is `_read_as_utf8`: pass
  `event_hooks=_EVENT_HOOKS` to every client there, and to an SDK through its
  `http_client`. Do not add exception types to the guards instead.
- **Why:** HTTPX decodes `.text` with the charset the server declares. When
  that charset cannot decode the body, reading it raises, even as an argument
  of a log call inside an error handler, and the person gets a 500. The SDK
  reads `.text` too. The errors include `AssertionError` and `TypeError`, and
  a guard that caught those would hide real bugs (G115).
- **Evidence:** `c395ca0a` (2026-12-23, diff review codex B1). A 400 reply that
  declared `charset=base64` made Analyze answer 500 on all three backends, and
  on Anthropic a 200 did too. `utf-16` without a byte order mark did it on
  OpenAI and Ollama.
- **Verify:** `python -m pytest tests/test_intake.py -k cannot_decode_the_body -q`
- **Status:** pinned for Photo Intake; documented for other provider clients.

## G291 — When an add can bring an item back from Trash

- **Rule:** take the title for the toast from the same place as the card's.
  A restored row keeps its stored title and authors
  (`restore_report.restored_card`), not the ones a provider or a form sent.
- **Why:** `insert_item` restores a trashed row that holds the same ISBN or
  barcode. The card then names the stored title, while a toast built from the
  request names the other one.
- **Evidence:** the title search's Wishlist toast, 2026-12-24. The title search
  in Add mode and the manual add had the same fault, fixed the same day
  (`9b8a3a10`).
- **Verify:** `python -m pytest tests/test_title_search_wishlist.py -k "trash or toast" -q`
- **Status:** documented.

## G292 — When a browser test ends in a teardown error that names outside hosts

- **Rule:** a server in that test, or in the test before it on the same worker,
  asked a real site. The call was refused. Run the file alone to find the test.
  Then route the answer in the browser, use a stub, or mark the test
  `@pytest.mark.refuses("host", ...)` when asking is what it checks.
- **Why:** `_boot_server` points the standard proxy variables at the local stub,
  which refuses every other host, and an autouse fixture compares the hosts seen
  with the ones declared. A late call is charged to the next test. Three calls go
  round the proxy: a cover from a typed address (`manual_cover.py`, its own
  transport), the Hungarian library (`oszk.py`, a subprocess), and the container's
  health check (`healthcheck.py`), which asks only 127.0.0.1 and which no browser
  test server loads.
- **Evidence:** two Store tests asked three live libraries until 2026-12-24, and
  one timed out in CI. The first full run under the guard named no other test.
- **Verify:** `python -m pytest tests/test_outbound_blind_spots.py -q`
- **Status:** enforced by the fixture; that test reads all of `app/` and pins the
  three blind spots.

## G293 — When an open page can write after somebody else signs in

- **Rule:** let the server decide who a write is for. Every sender names the owner the
  page was drawn for (library, user, reader), and `AuthMiddleware` refuses a mismatch
  before the route runs. There are four senders, and a new write uses one of them:
  htmx (the hook in `csrf.js`), `fetch` (the wrapper in `app.js`), an event stream
  (`shelfStream()`, never `new EventSource`) and a plain form (the `submit` listener in
  `csrf.js`, which asks `/api/page-check` first). A page with a layout of its own loads
  neither script, so it needs its own answer. On the page, keep what was typed or
  scanned and say why; do not reload. Follow every GET that can replace a form carrying
  the owner, and hand the first value on: a redraw must not put in the owner of the
  moment.
- **Why:** tabs share the sign-in cookie, so an open page sends its old fields under
  the new person's session. Two people who act for themselves both send `self`, so the
  reading-as check passes. A question the page asks first covers only the path that
  asks it, and the answer can be old when the write arrives. The value can only refuse:
  an absent one passes, so a sender that forgets it fails silently.
- **Evidence:** until 2026-12-25 only Send again asked first (`askWho` in
  `static/js/scan-queue.js`, plan review of `unsent-scans-say-why`, codex-R1); a new
  scan, a pick and the camera were filed for whoever was signed in. The magazine card's
  search redraws its form (plan review of `scans-that-go-astray`, codex-R1, R5). Every
  other page followed on 2026-12-27 (`8a94b5e1` to
  `c8bb7da6`). The general refusal then answered before the trip list's own
  sentence, and only the browser suite saw it (`8d2edde5`).
- **Verify:** `python -m pytest tests/test_page_owner.py -q`, and
  `python -m pytest tests/e2e/test_page_owner.py -q -m e2e`
- **Status:** pinned for every page on the base layout. `make check-csrf` catches a
  stream opened directly.

## G294 — When you call a camera barcode library, or change `scanner-engine.js`

- **Rule:** let `scanner-engine.js` own the libraries, and know these seven facts.
  1. html5-qrcode's `start()` resolves before its picture plays, and its
     `stop()` fails until then. Removing the video while `play()` is pending
     raises an uncaught error. End the tracks at once, hide the box, and stop the
     library on `playing`.
  2. html5-qrcode writes the usable width back into the caller's `qrbox`. That is
     0 for a box that is not shown, and the next start with that object throws.
     Pass a copy.
  3. ZXing clears the video element whatever it shows, in `controls.stop()` and
     also before it hands the controls over. So a late end of an old run blanks a
     newer one's picture. Put back the newer run's own stream, not what the element
     showed a moment before.
  4. In an Alpine component, `this.scanner` is a proxy and never equals the object
     you assigned. Read it back before you keep it for a comparison.
  5. html5-qrcode applies `aspectRatio` to a stream it has not handed over. If that
     fails, nothing can end the stream. Put the ratio in `videoConstraints`.
  6. If html5-qrcode's `play()` is refused, it raises an uncaught error and the
     preview stays dead until Stop. `scanner-engine.js` does not detect this.
  7. html5-qrcode measures its box when it starts. `$nextTick` is too early:
     `x-show` shows the element later, and the video is laid out 0 px wide. The
     engine waits until the box has a width.
- **Why:** each broke a cancelled or restarted camera in a way that no error named.
- **Evidence:** `camera-off-after-cancel`, 2026-12-24 (`9db2f3f2`, `938ab21e`).
- **Verify:** `python -m pytest tests/e2e/test_camera_cancel.py -m e2e -q`. A test
  that awaits a held promise inside `page.evaluate` hangs on broken code instead
  of failing, so start the camera without awaiting it there.
- **Status:** enforced by those tests.

## G295 — When you add a `##` heading or a link definition to `CHANGELOG.md`

- **Rule:** a release heading is exactly `## [X.Y.Z] - YYYY-MM-DD`. Any other
  `## ` line, or a line that starts `[words]: `, ends that version's notes.
- **Why:** `app/version.py` reads Shelf's version and the notes in Settings from
  this file. With a misspelt top heading Shelf shows the version before it, and
  the publish workflow refuses the tag after the GitHub release already exists.
- **Evidence:** `version-page`, 2026-12-24 (`ad32c411`).
- **Verify:** `python3 -m app.version` prints the top heading with `+source`.
- **Status:** enforced for the image by `scripts/check_image.sh`.

## G296 — When code parses JSON it did not write

- **Rule:** catch `(ValueError, RecursionError)`, never
  `json.JSONDecodeError` alone, and then check the type: `null`, a list or a
  number parses too. A route reading its body uses `app/json_body.py`'s
  `json_object`, which does both.
- **Why:** two kinds of bad text raise something else. Thousands of nested
  brackets raise `RecursionError`, which is no `ValueError`. A number of more
  than 4,300 digits raises a plain `ValueError`, which is no
  `JSONDecodeError`. Either is a 500 from a request, or a failed restore with
  no message from a backup.
- **Evidence:** the defect sweep of 2026-12-24 (`0f37ed92`, `3d98de83`): the
  routes that read a body by hand, and `archive_reader.py`.
- **Verify:** `python -m pytest tests/test_json_bodies.py -q`, and
  `python -m pytest tests/test_archive.py -q -k Unreadable`
- **Status:** pinned for the routes and the archive reader. A new parse site
  needs its own case.

## G297 — When a form or query number needs a bound

- **Rule:** put the bound inside the `Form` or `Query`, and the default after
  `=`: `x: FormInt = 14`. `StoredInt` and `FiniteFloat` are for a union or a
  list only: `x: StoredInt | None = Form(None)`. Never
  `x: Annotated[int, Ge(1)] = Form(1)`.
- **Why:** in that last form FastAPI drops the bound and says nothing. The
  route still works for every ordinary number, so only an out-of-range one
  shows it, as a 500 when SQLite binds it.
- **Evidence:** `4fe8e333`, 2026-12-24. The number types and how to write them
  are in the docstring of `app/row_ids.py`.
- **Verify:** `python -m pytest tests/test_row_ids.py -q`
- **Status:** pinned. The census reads the limits FastAPI kept, not the
  annotation, and fails for a parameter without them.

## G298 — When a browser test changes Shelf's script translations

- **Rule:** put the changed `#i18n-catalog` in the document response, before any
  script runs. To compare two languages, load the page twice and collect what each
  document shows on its own.
- **Why:** `t()` in `static/js/app.js` reads the catalog once and keeps it, so
  editing the element later changes nothing. A canvas that is already drawn keeps
  its old words too.
- **Evidence:** the plan review of `defect-sweep-2026-12j`, 2026-12-24. Its first
  test design edited the element on a loaded page.
- **Verify:** `python -m pytest tests/e2e/test_wrapup.py -m e2e -q -k catalog`
- **Status:** documented. That test routes the document.

## Graveyard

Retired entries land here with a one-line reason (refactored away, lint
fully covers it, etc.) so future sessions don't re-learn stale rules.

- **G172 — a unit test asserting the bytes the `/covers` mount serves had to
  repoint the mount's frozen directory** (retired 2026-11-30, Households 1a
  T13). There is no mount any more: `/covers/{name}` is a route that resolves
  `covers.COVERS_DIR` per call, so the per-test directory is the one served.

- **G94 — running the full E2E suite many times in one session exhausts a
  third-party trial quota** (retired 2026-09-10 by issue #123). The E2E suite
  no longer talks to the UPC Item DB trial API at all: every E2E server now
  serves it from a local stdlib stub (`tests/e2e/conftest.py::upc_stub`),
  wired into `_boot_server`'s fixed environment block with no per-test opt-in.
  Measured across a full `make test-e2e` run: `X-RateLimit-Remaining` was 78
  before and 77 after, a delta of exactly one, which was the measuring
  request's own cost — the gate makes zero live calls. The live check still
  exists, moved to `tests/contract/test_upcitemdb_live.py` (marked `live`,
  run only by `make test-contract`, off every gate); when the quota is spent
  it now **skips** with the reset time in the reason, rather than failing,
  which is the exact hand computation this entry's **Verify** block used to
  walk through. One sentence of the original warning survives and still
  applies: the `no_provider` / `quota` distinction is now pinned by two E2E
  tests (one of them dedicated to the `quota` arm), and loosening either is
  still the wrong fix if a UPC-related E2E test goes red.

- **G19 — bump `SW_VERSION` when a precached file changes** (retired
  2026-08-24). Refactored away: `SW_VERSION` is no longer typed by hand. It is
  `v` + the first 8 hex chars of a sha256 over the `PRECACHE` paths and their
  bytes, stamped by `make css` (`scripts/stamp_sw_version.py`) and verified by
  `make check-sw-version` (in `checks-fast`) and
  `tests/test_store.py::TestSwPrecacheDigest`. Changing a precached byte now
  renames the cache on its own, so a stale precache cannot survive a release.
  The `PINNED` digest dict is gone with it.

  Three sub-rules died with the entry, and it is worth knowing *why* rather
  than re-deriving them:

  - "Bump, never just re-pin" — there is nothing left to pin, and no way to
    bump without changing what the digest is over.
  - "Will `make css` actually rebuild `app.css`?" — the answer used to gate a
    manual step, which is why plans kept getting it wrong. (For the record it
    was subtle: Tailwind's `content` globs include `static/js/**/*.js`, and its
    extractor keeps bare English words that happen to name utilities, so
    `var shrink` emitted `.shrink`.) Being wrong about it is now free.
  - "Bump once per branch, not per commit" — the stamp is a pure function of
    the tree, so any commit is self-consistent.

  What did *not* retire: `sw.js` must never be added to its own `PRECACHE`,
  or the stamp would change the bytes it hashes and never converge. That is
  a lint now — `test_stamp_is_idempotent`.

- **G24 — a new Browse filter touches FOUR places or it silently drops**
  (retired 2026-08-24). This entry's claim was false when written. At retirement
  time, `app/routers/pages.py`'s `GET /browse` route was a **fifth missed**
  declaration site: it hand-declared nine filter query parameters, hand-rolled
  its own WHERE builder, hand-built its load-more querystring, hand-wrote its
  `any([...])` active-filter check, and never imported `app/browse_filters.py`
  at all. Issue #37 and the `feat/issue-37-browse-filter-registry` branch fixed
  this by making `/browse` derive everything from the registry, unifying both
  routes so they share the same filter source. The concrete divergence they fixed
  was dropdown *counts* — `/browse` computed them globally while `/api/search`
  computed them cross-filtered, so filter selections changed the numbers on the
  first interaction after loading a filtered URL.

  With that fix, the claim is now true: `app/browse_filters.py` declares the
  filter set once, and the five declaration sites now derive from it — the
  `hx-include` lists in `browse.html` and `fragments/filter_counts_oob.html`
  (14 of them, every one "all filters except my own", via the
  `filter_includes()` Jinja global), the condition groups in `search_items`
  (via `build_where(values, exclude=...)`, where a dropdown's cross-filter
  count group is just the where-clause minus its own filter), the name and
  chip lists in `static/js/browse.js` (via a `type="application/json"` block),
  `search_items`' own parameter list (via `values_from`), and `/browse`'s route
  handler. Adding a filter is one `BrowseFilter(...)` line. `tests/test_browse_filters.py`
  fails if a hand-written list reappears in either template or in the JS, and its
  signature guard is now parametrised over **both** routes — the half that closes
  the class, since a sixth site would have to reappear as a route parameter first.
  `tests/test_browse_parity.py` pins that the two routes render the same dropdown
  options for the same query string.

  Two live drifts were found during the original registry refactor, which is
  the argument for the lever in miniature: `filterNames()` in `browse.js` was
  missing `view`, and `has_filters` in `search_items` was missing `language` —
  so filtering by language alone offered no way to clear it. `/browse` going
  unnoticed for a further branch is the same argument at one remove.

  What did *not* retire, and is still a separate trap: htmx does **not**
  re-process OOB-swapped selects — their `hx-trigger` listeners die with the
  replaced node, so every dropdown change after the first would silently do
  nothing. `browse.js`'s `htmx:afterSwap` listener re-processes them, driven
  by the same registry. That half moved to **G6**, which already owns the
  htmx-lifecycle traps, rather than taking a new id.

- **G20 — sync the public repo by content, and never `git apply -3 -p2`**
  (retired 2026-08-24). Not refactored away — *relocated*. The knowledge now
  sits in the release procedure it applies to (`../CLAUDE.md` §Releasing
  Shelf, step 5), which had been quietly recommending the exact `git apply
  -p2` this entry warns against. Keeping the correction in a second file that
  the procedure never points at is the same one-fact-in-two-places failure
  this program exists to remove, and the two had already drifted into
  contradiction. Step 5 now replaces the tree with `git archive` rather than
  replaying a diff, and gates on both the `ls-tree` parity diff and a
  conflict-marker grep.

- **G41 — `basis-*` and `flex-*` of the same variant collide** (retired
  2026-08-24). Merged into **G43**, not deleted: both fire on the same trigger
  (authoring a responsive row), both are caught by the same gate
  (`tests/e2e/test_responsive.py`), and splitting one layout decision across
  two entries meant a reader who hit the seam question never saw the class
  question.

- **G25 — `_save_item` is NOT the single insert path; there are ~13**
  (retired 2026-08-24). Refactored away, satisfying the entry's own stated
  retirement condition (*"if this ever drops to ~1-2, retire this entry"*).
  `app/services/item_write.py::insert_item(db, fields)` is the only place that
  writes a row to `items`; all 13 sites call it — `_save_item`, manual add,
  scan, CSV import, photo-intake confirm, Hardcover sync and discover, ABS
  sync, the store's bare-wishlist fallback, the game/DVD/book adds, and archive
  import.

  Two properties do the actual work, and both are load-bearing:

  - **The column set is read from `PRAGMA table_info(items)`, not
    transcribed.** A hardcoded list would have been a fourteenth declaration of
    the item shape, drifting from `SCHEMA` the moment a migration landed.
  - **An unknown field raises rather than being dropped.** The failure G25
    described — a new column silently storing NULL on a path nobody audited —
    is now impossible in the other direction: a typo or a column that does not
    exist yet fails loudly, naming the field and pointing at G1.

  Fields left unset simply do not appear in the statement, so the column
  defaults in `SCHEMA` apply — the defaults live in one place too.

  `insert_item` takes a connection and must be called **inside** an existing
  `with get_db() as db:` block, never around one: several sites need the insert
  and their follow-up writes to commit together, and `cursor.lastrowid` is only
  meaningful on the connection that did the insert (G16, G18).
  `tests/test_item_write.py` fails if a raw `INSERT INTO items` reappears
  anywhere under `app/`.

  What did **not** retire: **G1**. Fresh databases and upgrades still build the
  schema by different routes, so every column still goes in both `SCHEMA` and
  `MIGRATIONS`. `insert_item` makes a sprung G1 trap noisier — it would raise
  on the path whose table lacks the column instead of failing silently — but it
  cannot prevent it.

## G204 — When a raw SQL statement named in a source-text allowlist becomes an f-string

- **Rule:** two lints key their allowlists on the statement's *source text*,
  not its rendered SQL: `tests/test_item_write.py`'s `RAW_UPDATE_ALLOWLIST`
  (raw `UPDATE items SET …`) and `scripts/check_items_live.py`'s physical-table
  read allowlist. Rewriting an allowlisted statement to build its predicate from
  a constant (`f"… WHERE {_MATCH_SERIES}"`) changes the key: update the entry to
  the new source text (`"series_name = ? WHERE {_MATCH_SERIES}"`) in the same
  commit. A plan that says "existing tests unedited" does not exempt these two.
- **Why:** the stale entry fails the lint (`test_raw_update_allowlist_has_no_stale_entries`,
  `make check-deleted`), and the new text is flagged as an unlisted raw write or
  read. Neither failure says "you renamed the predicate".
- **Evidence:** issues-270-273-series-followups T2 (`28d89a82`, the allowlist
  in `test_item_write.py`) and T3 (`4d15ef57`, `check_items_live.py:190`),
  2026-12-06.
- **Verify:** `python -m pytest tests/test_item_write.py -q && make check-deleted`.
- **Status:** documented.

## G205 — When an E2E test reads `localStorage` right after `expect_response`

- **Rule:** wait on a DOM change the same handler makes (the Store Mode
  `status-line` reaching `"N titles cached"`) before `pg.evaluate` reads
  `localStorage`. `with pg.expect_response(...)` returns when the HTTP response
  arrives; the page writes storage later, inside `r.json().then(...)`. When the
  page also drops keys on load (`dropForeignDatasets`) and fetches only after a
  queue flush, a key-count assertion can run against an empty store.
- **Why:** the read races the write and passes or fails by scheduling, so it
  looks like a flake (#264's second race) — worse under `make test-e2e-par`.
- **Evidence:** store-offline-also-in plan-review gemini R2/R3; T4 (`320ee514`)
  and T5 (`9ba54bb3`), `tests/e2e/test_store_pwa.py`, 2026-12-06.
- **Verify:** `grep -n "expect_response" -A4 tests/e2e/test_store_pwa.py` — each
  `localStorage` read after one is preceded by a `status-line` expect.
- **Status:** documented.

## G206 — When JS fills a `t('…{x}…')` placeholder with text a user typed

- **Rule:** pass the value through a function —
  `.replace('{x}', function () { return value; })` — not as the replacement
  string. A string replacement expands `$&`, `$'`, `` $` `` and `$$`, so a title
  or library name containing `$&` renders mangled.
- **Why:** `String.prototype.replace` treats a string second argument as a
  pattern. Numbers and server-generated codes are safe; free text is not.
- **Evidence:** store-offline-also-in T3 (`946b024c`, `store.js` "Also in"
  note), 2026-12-06. Pre-existing instances with user text remain, e.g.
  `static/js/duplicates.js:153` (`{title}`); 47 `.replace('{…}', <var>)`
  call sites in `static/js/` at that commit, most with numbers.
- **Verify:** `grep -rn "\.replace('{[a-z_]*}', [a-zA-Z]" static/js | grep -v vendor`
  and check which arguments carry user text.
- **Status:** documented; lint candidate (flag a string-variable replacement
  for placeholders known to carry user text).

## G207 — When an E2E test simulates `localStorage` quota exhaustion

- **Rule:** enforce a **total-bytes budget across all stored keys** in the
  `Storage.prototype.setItem` stub (summing every other key's `k.length + v.length`
  plus the incoming write), and populate the optional key *before* growing the
  primary key. Never simulate quota failure solely with a key-prefix check like
  `if (k.startsWith('optional-prefix')) throw`.
- **Why:** real browsers enforce one shared per-origin quota across all keys. A
  prefix-only throw exercises the optional key's `catch` branch but is blind to
  a previously stored optional key consuming the quota needed by the primary
  key's next update — leaving the primary cache permanently stuck while the
  optional cache stays stored.
- **Evidence:** `store-offline-also-in` diff review F1, fixed `60ce022a` (2026-12-06):
  `test_a_full_storage_drops_only_the_other_libraries_codes` passed with a
  prefix-only stub, while a 733-byte total-quota probe left `shelf-store-data:1:1`
  stuck on 1 title (newly owned book answered `NOT IN LIBRARY` offline) while
  `shelf-store-elsewhere:1:1` (500 B) stayed cached.
- **Verify:** `grep -rn "Storage.prototype.setItem" tests/e2e/` — check that any
  quota mock models total stored size rather than rejecting one key prefix.
- **Status:** documented.

## G208 — When a new table is a cascading child of `items`

- **Rule:** decide its **duplicate-merge rule** in the same task that adds the
  table. `item_merge.reparent_children` moves every child of the merged-away
  item to the keeper before the hard delete; a child it does not move is
  dropped by `ON DELETE CASCADE` with no error. Add a `reparent(db, keep, other)`
  in the table's own service module and call it from `reparent_children`, so
  the module that owns the table stays the only one that names it.
- **Why:** the merge is silent. `lists.reparent` moves the item's wishlist
  membership to the keeper, so a cascade-dropped claim left a wished-for item
  unclaimed: a second gifter could claim the same present, and the first
  claimer lost theirs without being told.
- **Evidence:** `feat/gift-wishlists`, plan-review codex R2 (2026-12-07); fixed
  in T7 `4e4f417b` with `gifts.reparent` (`UPDATE OR IGNORE`, one claim per
  item) and `tests/test_gifts_merge.py`.
- **Verify:** `grep -n "REFERENCES items(id) ON DELETE CASCADE" app/database.py`
  — each table it lists has a line in `item_merge.reparent_children` or a
  comment there saying why it is dropped.
- **Status:** documented. Lint candidate: compare the cascading children of
  `items` against the calls in `reparent_children`.

## G242 — When middleware writes a cookie after the route has run

- **Rule:** check whether the response already sets or deletes that cookie
  (`_sets_cookie` in `app/main.py`) before you add one. The last `Set-Cookie`
  wins in the browser.
- **Why:** `AuthMiddleware` refreshed a session past half its life after
  `call_next`. On `/logout` the new cookie followed the deletion, so the user
  stayed signed in. On a password change it followed the new cookie with one at
  the old `token_version`, so the user was signed out. Both need a session more
  than 3.5 days old, so no ordinary test met them.
- **Evidence:** `d72dc3c7`, 2026-12-15 (security-low-batch plan review codex-R1;
  the password half was found in triage).
- **Verify:** `python -m pytest tests/test_auth_cookie_secure.py -q`
- **Status:** documented; pinned for both routes.

## G243 — When an E2E test proves something works offline

- **Rule:** cut the server off as well. Playwright's `context.set_offline(True)`
  does not stop the **service worker's** own requests, so `/store` can load from
  the server while the page reports itself offline. Run the page through
  `header_proxy` and close it first (`_cuttable` in `tests/e2e/test_sign_out.py`).
- **Why:** a missing cache entry then passes the test that exists to catch it.
- **Evidence:** a probe saw `GET /store 200` reach the server under
  `set_offline`, 2026-12-15 (`d72dc3c7`). `test_upgrade_first_load.py` cuts
  the server since `65c6415d` (2026-12-21): with one library missing from the
  cache, its Store test went red with the cut and green without it.
  `test_store_pwa.py` and `test_base_path.py` still use `set_offline` alone.
- **Verify:** `grep -rln "set_offline" tests/e2e` and check each file for a cut.
- **Status:** documented; the two older files are in the backlog.

## G244 — When a respx test asserts that a host is not called

- **Rule:** write `with respx.mock(assert_all_called=False) as router:` and
  register on `router`. With the decorator form **in parentheses**, respx builds
  a local router, while `respx.get(...)` registers on the global one. Nothing
  matches, and the test asserts on a route that can never be called.
- **Why:** a broad `except Exception` in the code under test (`covers._download`
  has one) hides the unmatched request, so the test is green on old and new code.
- **Evidence:** caught in security-low-batch T5 (`10056ccd`, 2026-12-15) only
  because the test stayed green on the old code (G31).
- **Verify:** `grep -rn "@respx.mock(" tests` — a hit must register no route.
- **Status:** documented. Lint candidate.


## G245 — When you change the installed app's manifest

- **Rule:** never change the served `id` (`web_manifest` in `app/main.py`:
  `<base path>/store`), and never move the manifest's address. Change
  `start_url` in the file; the `id` stays what it was.
- **Why:** an app installed before the manifest had an `id` is known by its old
  `start_url`. Any other `id` makes the browser treat Shelf as a second app, and
  with no `id` Chrome refuses a changed `start_url`. An `id` resolves against the
  **origin** of `start_url`, not against the manifest, so it cannot be a fixed
  string in the file under `SHELF_BASE_PATH`.
- **A new top-level path has a second cost:** an install whose
  `SHELF_BASE_PATH` equals it gets that path's redirects unprefixed
  (`rewrite_location`). Add it to the list in `docs/configuration.md`.
- **Evidence:** `6d2a2eb3`, 2026-12-16 (#297; MDN's `id` page and web.dev's
  manifest-updates page, read that day; plan review codex-R1).
- **Verify:** `python -m pytest tests/test_store.py -q -k manifest`
- **Status:** documented; the `id` is pinned at the root and under a sub-path.

## G246 — When a browser test holds a routed request

- **Rule:** while a `page.route` handler holds a request, wait with
  `page.wait_for_timeout`, never `time.sleep`.
- **Why:** the sync Playwright API runs route handlers only while a Playwright
  call is in progress. A plain sleep in the polling loop blocks the handler, so
  the request never arrives and the test times out on a correct page.
- **Evidence:** `cf719362`, 2026-12-16 (`tests/e2e/test_start_page.py::_poll`).
- **Verify:** `grep -n "time.sleep" tests/e2e/*.py` — no hit beside a `page.route`.
- **Status:** documented.

## G247 — When adding an htmx target on Browse that is not the results

- **Rule:** exclude it from the `htmx:afterSwap` listener in
  `static/js/browse.js`, which rewrites the address and the stored filters
  after every swap on the page.
- **Why:** `updateUrl()` rebuilds the query from the controls and drops the
  default sort. The address loses an explicit `sort=newest`, and a reload then
  applies the device's last sort instead.
- **Evidence:** `12072228`, 2026-12-16 (plan review codex-R2).
- **Verify:** `grep -n "target.id === 'saved-searches'" static/js/browse.js`
- **Status:** documented; `tests/e2e/test_saved_searches.py` pins the panel.

## G248 — When adding a control to the Browse toolbar

- **Rule:** run the whole browser suite, not only the Browse files. The title
  row wraps from 640px up, so one more button moves the ones after it.
- **Why:** the Saved searches button pushed **Columns** under the Select
  button's hover tip, which took the click. Only `test_rating.py` failed; the
  widths and the Browse files were all green.
- **Evidence:** boundary suite at `dca0f34d`, 2026-12-16.
- **Verify:** `grep -n "pointer-events-none absolute" app/templates/browse.html`
- **Status:** documented; the tip now lets clicks through.

## G249 — When a message renders inside a panel that scrolls

- **Rule:** put it beside the control that takes focus, and in the browser test
  compare its rectangle with the panel's. `to_be_visible()` is not enough.
- **Why:** autofocus scrolls the panel to the field. A message above a long
  list is then out of sight, and Playwright still calls it visible.
- **Evidence:** saved searches at 50 rows on a phone, 2026-12-16 (diff review
  codex-B1).
- **Verify:** `python -m pytest tests/e2e/test_saved_searches.py -q -m e2e -k full_list`
- **Status:** documented; the panel words a refusal beside its field.

## G250 — When a list loads more rows as the reader scrolls

- **Rule:** set `overflow-anchor: none` on a wrapper around the list, not on
  the loading sentinel or the grid, where it has no effect. Then check what
  Back does: without anchoring, the browser stops at the end of the first
  batch, so the page must restore the place itself. Keep that place per history
  entry, because one list page can link to another.
  The reader's own input ends the restore, but a key that scrolls nothing (a
  bare modifier, reload, Back) must not: the page would save a partial offset.
- **Why:** with scroll anchoring on, the browser follows the end of the list as
  each batch lands. The sentinel stays on screen, so one scroll loads every row.
- **Evidence:** Browse, 300 items: one scroll loaded all 300, and 120 with the
  wrapper rule. `defect-sweep-2026-12g` T6 (`7b1c515c`, 2026-12-16).
- **Verify:** `python -m pytest tests/e2e/test_browse_place.py -q -m e2e -k one_scroll`
- **Status:** pinned by that file.

## G251 — When a test helper waits for a server it started on a port

- **Rule:** a healthy answer on the port does not prove that your process gave
  it. Check that the process is still alive, and wait for its own ready line.
- **Why:** the port is picked before the server binds it. Another worker's
  server can take it first and answer `/health`, and the test then runs against
  the wrong database.
- **Evidence:** `defect-sweep-2026-12g` T1 (`b28e1879`, 2026-12-16).
- **Verify:** `python -m pytest tests/e2e/test_boot_server.py -q -m e2e`
- **Status:** pinned by that file; `_boot_server` is the one helper to use.

## G252 — When a listener must know which element sent an htmx request

- **Rule:** decide at `htmx:beforeSend`, and remember the request by its XHR
  (`evt.detail.xhr`, in a `WeakSet` or on a listener added to it). Do not read
  `detail.elt` at `htmx:beforeSwap`. To act on the reply, read
  `xhr.responseText`, not the first card in the list.
- **Also:** an expired session reaches `fetch` as a **200 sign-in page**,
  because it follows the 303 to `/login`. Check that the reply holds what you
  asked for before you insert it. htmx gets **401 with `HX-Redirect`** instead
  (G117), and leaves the page before `htmx:beforeSwap`. A control that must stay
  on the page cancels at `htmx:beforeOnLoad`, on a listener added to the sender at
  `beforeSend` and removed at `loadend`: a swap may take the sender off the page
  while its request is out, and then its events never reach `<body>`. On Scan and Shelf
  Fill a new card's cover check is stopped there too, without a message, known by its
  sender's `data-cover-pending`. An Add into the results list stays on the page at
  such a 401 too (`isAddToResults`, `58736c16`), by a `WeakSet` apart from the one for
  scans: that one also decides "Scan failed" at `beforeSwap`. `detail.elt` can be absent on a test's
  synthetic event.
- **Why:** htmx sets `detail.elt` again for each event, and at `beforeSwap` it is
  the swap target. Two answers can overlap, so the first card in the list may
  belong to the other one.
- **Evidence:** `c08eab57`, `b732ef4b` (2026-12-16, plan `scan-result-sounds`);
  htmx 2.0.4. Reading the sender at `beforeSwap` let the sign-in page into the
  results. The 401 for htmx came in `ea346a05` (2026-12-18).
- **Verify:** `python -m pytest tests/e2e/test_scan_failures.py tests/e2e/test_scan_sounds.py -q -m e2e`
- **Status:** pinned for the scan form and its cards.

## G209 — When a plan enumerates the writers of a column that names a user

- **Rule:** grep for the scope user as well as for the column. A census of
  `REFERENCES users` writers built from `INSERT … (created_by…)` call sites
  misses two shapes: a write whose value is `household.SCOPE_USER_SQL` (the
  user is read inside SQL, so no Python argument names them), and a second
  writer that upserts the same table outside the funnel
  (`item_write.fill_personal_if_unset`). Search
  `grep -rn "SCOPE_USER_SQL\|scope_user(" app/` and every `INSERT INTO <table>`
  of each class table.
- **Why:** both shapes hit the same foreign-key 500 the census exists to close,
  and nothing fails until a user is deleted mid-request.
- **Evidence:** `feat/gift-wishlists` plan-review codex R1
  (`borrow_requests.decline_pending_for_items` writes `decided_by =
  SCOPE_USER_SQL`; reached from trash, privacy edits and merge) and R3
  (`fill_personal_if_unset`). Fixed in T9 `2efa1274` and T10 `1b7dfab9`; the guard
  moved into `item_write._personal_user` so every personal writer shares it.
- **Verify:** `grep -rn "require_live_user" app/ | wc -l` against
  `grep -rn "SCOPE_USER_SQL" app/services/*.py` — every write site is guarded.
- **Status:** documented.

## G210 — When a test deletes the signed-in user to reach a route's write

- **Rule:** deleting the user cascades away their `household_members` rows
  **before** any route dependency that reads membership. A gate that checks
  membership (`require_gifter`, a borrow request's role check, a cancel's
  cross-library lookup) then refuses first (404 or 403), and the route's own
  in-transaction re-check is never reached. Either make the refusal answer
  `UserGone` when the user row is gone (`routers/gifts.py::require_gifter`), or
  pin the inner check with a second test that overrides the gate
  (`app.dependency_overrides`) and deletes the user after it.
- **Why:** a mutation that removes the inner `require_live_user` stays green
  under a `ghost_user` test alone — the gate's 404 hides it (G108).
- **Evidence:** `feat/gift-wishlists` T6 `4dcdb439` (the claim's re-check needed
  the override test) and T10 `1b7dfab9` (borrow cancel keeps its 404; its
  requests cascade with the user too). `tests/conftest.py::ghost_user` deletes
  inside `app.auth.identify`, once per user.
- **Verify:** `grep -n "def ghost_user" tests/conftest.py`
- **Status:** documented.

## G253 — When adding an E2E file, or importing a fixture from another one

- **Rule:** assume earlier files have already used the server. Do not expect an
  empty list or a free unique name. Make a seeding fixture reuse its row, and
  stub `/api/recent-scans` when a test counts the cards on the Scan page.
- **Why:** `make test-e2e` is serial and gives every file one server.
  `make test-e2e-par` gives each worker its own, so it can pass a file that the
  serial run fails. Local runs are parallel. CI runs six serial slices before a
  release is tagged, and a slice sees a clash only between its own files. The
  nightly run on `main` is the only full serial run, and it can find a clash
  after the tag. The check below finds it sooner. A fixture imported into a second
  file is a second fixture, whatever its scope: it runs again.
- **Evidence:** plan `scan-result-sounds`, 2026-12-17: 66 setup errors at
  `266598c9` (fixed in `dc99c68b`), then 11 failures from 20 old cards in the
  scan history. Both had passed `make test-e2e-par`.
- **Verify:** before the final run, run the new file after a file that uses the
  same page, in one command without `-n`:
  `python -m pytest tests/e2e/test_scan.py tests/e2e/test_scan_sounds.py -q -m e2e`
- **Status:** documented.

## G254 — When a Browse filter is a checkbox, or a reply replaces filter controls

- **Rule:** read and write a checkbox through `checked`, never `.value`, and
  fire `change` when code clears it. Keep it out of `filter_counts_oob.html`.
  A reply that replaces controls must be dropped when a newer request for the
  same results is out (`dropLateReplies` in `static/js/browse.js`).
  Send a reset with `runSearch`, not with a `change` event on a `<select>`.
- **Why:** a checkbox's `.value` is `1` ticked or not, so the chip, the address
  and the stored filters all say it is on, and writing `.value` means it can
  never be ticked again. A late reply puts back the old `<select>`, and the
  next request is built from that.
- **Evidence:** plan `location-sublocations`, 2026-12-17 (`54b81017`). Without
  each line, `tests/e2e/test_browse_sublocations.py` (`a9f86455`) goes red.
- **Two choices before the first reply:** the controls cancel each other with
  `hx-sync` (G261). `dropLateReplies` now covers only `htmx.ajax` searches.
- **Verify:** `grep -n "el.checked\|dropLateReplies" static/js/browse.js`
- **Status:** documented.

## G255 — When something printed or sent out holds a row id

- **Rule:** an id in a printed code or a shared link is stable only within one
  database's history. The table needs `AUTOINCREMENT`, so a deleted id is not
  given out again. A restored backup moves the counter back, and the portable
  archive carries no ids. Say both on the page that tells people to print it.
- **Why:** the wrong id does not fail. It opens another row of the same kind,
  and nobody can correct a label already on a box.
- **Evidence:** plan `location-page-labels`, 2026-12-17 (`35af046a`); the docs
  say it in `docs/user-guide/locations.md`, *What a label does when things
  change*.
- **Verify:** `grep -n "CREATE TABLE IF NOT EXISTS locations" -A2 app/database.py`
  shows `AUTOINCREMENT`.
- **Status:** documented.

## G256 — When a label in a template turns from text into a link

- **Rule:** grep `tests/e2e/` for the old tag before you commit. An XPath such
  as `//span[normalize-space(text())='…']` names the tag, not the meaning. Give
  a new control a `data-testid`, and let a shared helper accept both.
- **Why:** the unit gate does not run the browser tests, so the break appears
  only at the next boundary suite, several commits later.
- **Evidence:** `e9ba85ef` made the location names in Settings links;
  `tests/e2e/test_settings.py` went red at `90665598`, fixed in `9d3d7bed`.
- **Status:** documented.

## G257 — When you read or delete `item_links` by pair

- **Rule:** use `DISTINCT`, or key the rows by item id. The same pair can be
  stored as `(a, b)` and as `(b, a)`. A delete must name both orders, in one
  parenthesised group, so that the household checks cover the whole of it.
- **Why:** `link_items` sorts the two ids, but a merge moves each end to the
  kept item without sorting (`item_merge.py`, two `UPDATE OR IGNORE`). The
  unique key is on the ordered pair, so it accepts both rows and one item is
  listed twice.
- **Evidence:** plan `owned-formats`, 2026-12-17: plan-review codex R9, seen
  with both updates replayed; `editions._adaptations` (`bbb03d6a`).
- **Verify:** `grep -n "UPDATE OR IGNORE item_links" app/services/item_merge.py`
- **Status:** documented.

## G258 — When a script must find an element the server rendered

- **Rule:** give the element a `data-` attribute and select that. Never select
  by styling classes such as `.bg-shelf-card.rounded-xl`.
- **Why:** any later element with the same look comes first in the document, and
  the script then returns early. Nothing fails: the button is just not there.
- **Evidence:** the account menu took the card's classes in `5bad82e1`
  (2026-09-19), and **Open in Komga** and **Open in RomM** were gone for three
  months. Found by the diff review of `owned-formats`, 2026-12-17.
- **Verify:** `grep -n "data-item-metadata" app/templates/item_detail.html static/js/komga-item.js static/js/romm-item.js`
- **Status:** documented. Lint candidate: class selectors in `static/js`.

## G259 — When a reply sends an element out of band (`hx-swap-oob`)

- **Rule:** make sure the page already renders an element with that id before
  the first reply arrives. An out-of-band swap only replaces an element that is
  there; it never inserts one. Pin it with a browser test that reads the
  element after a real reply, not with a unit test of the reply alone.
- **Why:** htmx drops an out-of-band element with no target without an error,
  and every unit test of the reply still passes, because the reply is right.
- **Evidence:** Shelf Fill sessions sent `#fill-session-counts` out of band
  with every recorded scan, but the page never rendered it, so the counts were
  never shown. Found by the browser test of `cataloging-sessions` and fixed in
  `5cc07b2b` (2026-12-17). The same commit's unit pin first counted
  `id="fill-session-counts"`, which also matches
  `data-testid="fill-session-counts"`: count ` id="…"` with its leading space.
- **Verify:** `grep -n "fill_session_counts.html" app/templates/fragments/fill_session_panel.html`
- **Status:** documented.

## G260 — When a card asks a question that several devices can answer

- **Rule:** claim the decision in the transaction that inserts the row, not
  before it and not after. Open `fill_sessions.claiming(...)` round the filing;
  `insert_item` and `promote_wishlisted` consume it on their own connection, and
  a lost race raises, so the row rolls back. Anything the same request saves on
  another connection first (a learned barcode, a log row) must wait for the claim.
- **A claim can be spent and then rolled back.** A caller that catches an error
  outside its block and files again must call `rearm_claim()` first, or the second
  attempt files an item that no entry records.
- **Why:** a check before a network lookup is stale when the lookup returns, and a
  check after the insert finds the item already filed. Both answers then file one.
- **Evidence:** `baf8c569`, `6b28fc07` (2026-12-18, plan `defect-sweep-2026-12h`).
  Two pressings picked for one put-aside scan filed two items. The learned barcode
  was found by the plan review: it committed long before the insert.
- **Verify:** `python -m pytest tests/test_fill_sessions_resolve.py tests/test_fill_sessions_service.py -q`
- **Status:** pinned for Shelf Fill.

## G261 — When a control's own reply replaces that control

- **Rule:** give it `hx-sync="<selector>:replace"`, naming an element that stays
  in the page, and write it on the control, in the page copy and in the
  out-of-band copy. Never write it on a wrapper: `hx-sync` is inherited, so a
  load-more marker inside would cancel a search.
- **Why:** htmx queues a second request on the element that sent the first. The
  first reply replaces that element, and the queued request is lost with it.
- **Test it with the first reply held.** htmx writes a console error for every
  cancelled request; the `htmx.logger` hook in `static/js/app.js` drops it, so
  such a test ends with `assert_page_quiet` like any other.
- **Evidence:** `b91fdae2` (2026-12-18, plan `defect-sweep-2026-12h`); htmx 2.0.4.
  Changing Location twice on Browse kept the first choice.
- **Two controls that can replace the same card** need it on both, naming the card:
  the one that writes gets `replace`, the other gets `drop`. Without it a slow lookup
  can take the card away from a write that is still out, and its answer is lost. Hold
  each reply in turn in the test. (Magazine card, `test_a_confirm_wins_over_use_result`,
  2026-12-27.)
- **Verify:** `python -m pytest tests/test_browse_filters.py -q -k NewestChoice`
- **Status:** pinned for every control that targets `#item-grid`.

## G262 — When a feature gets its first gated URL on a page that stays open

- **Rule:** check `tests/test_feature_sweep.py` as well as the feature registry.
  If the page's body now renders a URL the feature gates, move the feature into
  `SWEPT`, and render that control only when the feature is on.
- **Why:** the sweep compares the whole set. A disabled button with an `hx-post`
  counts as a gated URL; a link to the provider's own site does not.
- **Evidence:** `18c2c379` (2026-12-19, plan `abs-finished-listens`). The Check
  button on the Account page was the first page control of `abs_sync`.
- **Verify:** `python -m pytest tests/test_feature_sweep.py -q`
- **Status:** pinned by the sweep.

## G263 — When one person's request reads or writes across their libraries

- **Rule:** open every other library under `household_scope(hid)`,
  `user_scope(uid)` **and** `public_scope()`, and take the library ids from a
  fresh membership read. Check the **role** and the match again under the write
  lock, not only membership: a view keeps the role its connection opened with, so
  a reader made a viewer meanwhile still sees private items through it. Use `cross_library.each_library` or `abs_finished.open_library`; do not
  write a third loop.
- **Why:** a connection fixes what it may see when it opens. Without
  `public_scope()` an owner or member sees private items there, and no
  cross-library page may name one. The library ids in the request's user dict
  can be older than the membership.
- **Evidence:** `18c2c379`, `14fb8b2c` (2026-12-19, plan `abs-finished-listens`).
  Found by the plan review before any code was written; the role half by the
  diff review.
- **Verify:** `python -m pytest tests/test_cross_library.py tests/test_abs_finished_import.py -q -k private`
- **Status:** pinned for both helpers.

## G264 — When one request opens a connection for each of many rows

- **Rule:** hold one idle `with get_db():` round the loop, with no statement run
  on it, and measure the loop on a real disk, not on tmpfs.
- **Why:** SQLite checkpoints the WAL and deletes it each time the last
  connection closes. A loop that opens and closes its only connection pays for
  that on every row. An idle connection has no transaction, so it holds no lock
  and keeps no old snapshot.
- **Evidence:** `14fb8b2c` (2026-12-19). Importing 500 finishes took 10.7 s, and
  4.6 s with the idle connection; on tmpfs the slow form took 1.7 s.
- **Verify:** `grep -n "An idle connection" -A4 app/services/abs_finished.py`
- **Status:** documented.

## G265 — When a capped list mixes rows the reader will take with rows they may skip

- **Rule:** fill the cap with the rows that are ticked by default first, then with
  the optional ones. "Act on these, then check again" must always move the list on.
- **Why:** rows the reader leaves come back on every check. Enough of them fill
  the cap for good, and everything older can never be reached.
- **Evidence:** the diff review of `abs-finished-listens` (codex-B3, 2026-12-19).
  500 possible duplicates hid every older new finish.
- **Verify:** `python -m pytest tests/test_abs_finished_import.py -q -k possible_duplicates`
- **Status:** pinned for the Audiobookshelf import.

## G266 — When a flag must clear as soon as an htmx request ends

- **Rule:** if the element that sent the request can leave the page first, clear
  the flag on the request's own XHR `loadend`, not on `htmx:afterRequest` or a
  swap event.
- **Why:** a detached element's events reach nobody in the page. A swap event
  still fires on the target for a good reply, but not for a 500, a retargeted
  refusal or a dropped connection, so the control stays disabled for good.
- **Evidence:** the Check button on the Account page (diff review codex-B7,
  2026-12-19); observed in Chromium with htmx 2.0.4 over eight endings.
- **Verify:** `grep -n "loadend" static/js/components.js static/js/app.js`
- **Status:** pinned by `test_check_waits_for_the_import_however_it_ends`.

## G267 — When an action reports success and then reloads the page

- **Rule:** save the message under `shelf-bulk-flash` before the reload, as
  Browse's bulk actions do. Read the toast after the navigation in a browser test.
- **Why:** the reload discards a toast shown on the outgoing page, whatever its
  timer says. Nothing fails, so the message is simply never seen.
- **Evidence:** `3626323e` (2026-12-19). `bulkUpdate()` had always called
  `showToast` and then reloaded; found by the plan review of `disc-formats`.
- **Anything stored for the next page beside the message carries its owner**
  (`shelfPageOwner()`: person and library) and is used only when it matches.
  Another tab can sign somebody else in before the reload arrives. The message
  is always shown (`storeBulkFlash`, 2026-12-29; pinned in
  `tests/e2e/test_page_owner.py`).
- **Verify:** `grep -n "showToast\|shelf-bulk-flash\|location.reload" static/js/browse.js`
- **Status:** pinned by `test_bulk_sets_and_clears_the_disc_format_of_the_films_only`.

## G268 — When adding a group to Browse's bulk bar

- **Rule:** the bar sticks to the bottom and wraps, so each group adds height on
  a phone. Keep its half-screen cap and inner scroll, and run the whole browser
  suite: the test that breaks may be about something else.
- **Rule (the first tap):** nothing may appear or move on the first tap after
  **Select**. Below `lg` the short row is there from the start, and **Deselect
  All** keeps its place (`invisible`, not `x-show`). Anything that opens on that
  tap takes a quick second tap meant for the next card.
- **Why:** at 320 px wide the stack reached the page's own controls and covered
  **Done**, so select mode could not be left without clearing the selection.
- **Evidence:** `93ccd4e5` (2026-12-19). The disc format group turned a base-path
  test red; five files of bulk and layout tests had passed. Width is G43's half.
  First tap: `38b4ca32` (2026-12-24). On the old bar 0 of 16 pairs of quick taps
  at 390x844 selected both cards, with 100 to 500 ms between the taps.
- **Verify:** two hits:
  `grep -n 'max-h-\[50vh\]\|id="bulk-panel"' app/templates/browse.html`
- **Status:** pinned by `test_bulk_bar_leaves_half_the_screen_and_reaches_its_last_control`
  and by `tests/e2e/test_bulk_bar_phone.py`.

## G299 — When something small hangs from a button on a page used on a phone

- **Rule:** keep a tip or panel inside the window at 320 and 390 px while it is
  open. Below `sm`, position it against the row (`inset-x-0`), not the button.
- **Why:** on a phone one element past the edge lays the whole page out wider,
  and everything moves when it goes. No desktop test shows it, and a tip shown
  once per browser is missed by a check that reloads the page.
- **Evidence:** the first-use tip on Browse's **Select** ended at 447 px in a
  390 px window (`4596a517`, 2026-12-24). It showed as one lost tap in a combined
  run that looked like machine load.
- **Verify:** `python -m pytest tests/e2e/test_bulk_bar_phone.py -q -m e2e -k first_use_tip`
- **Status:** pinned for that tip.

## G269 — When an import refuses one field because the match is doubtful

- **Rule:** refuse the identifier too. Test the same file imported twice, and
  compare every guarded field after each pass.
- **Why:** an identifier written on a doubtful match is the proof the next run
  trusts. The guard then holds once and fails on the second import.
- **Evidence:** diff review of `disc-formats` (codex-B1, 2026-12-19). An archive
  Update kept a film's DVD format but wrote the Blu-ray's UPC, so the second
  Update matched by UPC and replaced the format.
- **Verify:** `python -m pytest tests/test_archive_fidelity.py -q -k repeated_update`
- **Status:** pinned for the disc format (`disc_format.withheld`) and for the
  digitization state and note, which are refused together
  (`digitization.withheld`). For every other field, `import_pairs` pairs each title
  again in memory with the values the rows would write, and sets the title aside
  if the next import would differ (the second-run check).

## G270 — When an htmx form field has a limit the server also checks

- **Rule:** if the server can answer with the field still invalid, put
  `novalidate` on the form and let the server judge it. In a test, make the value
  invalid with a real key press, never with `fill()`.
- **Why:** htmx asks the browser whether the form is valid and, when it is not,
  sends nothing and says nothing. A note refused as too long, then edited but
  still too long, could not be sent again and the reader saw no reason. The
  browser counts `maxlength` only on text a person edited, so a page load or
  `fill()` never shows the fault. For free text, leave `maxlength` off as well:
  it cuts a long paste without a word and counts an emoji as two where Python
  counts one.
- **Evidence:** `fcbc8497` (2026-12-19), the item page's digitization note. The
  first browser test of it passed with `novalidate` removed. The diff review
  (codex-B6) then found its `maxlength` cutting a valid note by one letter.
- **Verify:** `python -m pytest tests/e2e/test_digitization.py -q -m e2e`
- **Status:** pinned for that form. Lint candidate: an `hx-post` form holding a
  `maxlength` field without `novalidate`.

## G271 — When a server-wide switch warns with a count from one library

- **Rule:** trace the warning's query and the switch's effect separately. When
  the effect reaches every library, say so whenever the switch would go off,
  even when the count here is zero. Keep the count scoped to this library, and
  never show another library's number.
- **Why:** `checkouts_live` and `items_live` hold only what the active library
  shows this reader. Turning Lending off stops the overdue reminders before the
  job enters its loop over libraries. From an empty library the count is zero,
  and the only warning disappeared.
- **Evidence:** `d8295e64` (2026-12-20), the feature guide, found by the plan
  review (codex-R2). The Features card and the profiles followed on 2026-12-25:
  `Feature.always_warn` opens the warning whatever the probes count.
- **Verify:** `python -m pytest tests/test_setup_guide_page.py tests/test_settings_features.py -q -k lending`
- **Status:** pinned for the guide, the Features card and the profiles.

## G272 — When a page reads its own address to choose what to show

- **Rule:** read it on `hashchange` and `popstate` as well as at load. In a
  browser test, follow a second link from the open page and compare the field's
  top with the sticky bar's bottom; `to_be_in_viewport()` accepts a field the
  bar covers.
- **Why:** a link that changes only the `#id` does not load the page again, so
  a component's `init()` never runs. The browser scrolls to the field by
  itself, under the sticky bar, or nowhere when its tab is hidden. The very
  same address again fires `popstate` but no `hashchange`.
- **Evidence:** Settings' `?tab=…#…` links, 2026-12-20, found by the diff review
  (codex-B1). Every earlier test began with a fresh load and passed.
- **Verify:** `python -m pytest tests/e2e/test_settings_links.py -q -m e2e`
- **Status:** pinned for Settings.

## G273 — When a Browse control navigates away using the live filters

- **Rule:** write the address before the request leaves. In an
  `htmx:beforeRequest` listener for that control, call `updateUrl()`, so the
  history entry Back returns to holds exactly the values the request sent.
- **Why:** `updateUrl()` otherwise runs only in `htmx:afterSwap`, after the
  search's 300 ms debounce has fired and swapped the grid. A click inside that
  window sends the typed query, but the page leaves before the swap, and Back
  lands on the previous address.
- **Evidence:** Surprise me, `17cf987d`, 2026-12-20 (plan review codex-R2).
- **Verify:** `grep -n "browse-random') this.updateUrl" static/js/browse.js`
- **Status:** pinned by `test_click_inside_the_search_debounce_keeps_the_typed_query` in `tests/e2e/test_browse_random.py`.

## G274 — When code reads or writes "the current user" while someone may be reading as a reader

- **Rule:** decide which person it means. Reading state, reads, the journal,
  Up Next, the goal and imports follow the scope user (`SCOPE_USER_SQL`,
  `household.scope_user`). Audit columns, a person's own lists (saved
  searches, gift claims), role checks and membership re-checks follow the
  actor (`ACTOR_SQL`, `household.actor`). A route that uses the signed-in
  user's external account (a Hardcover token) with scope-user state takes
  `Depends(require_self)`. The page names its person on
  every write by itself (G293), so a new caller adds nothing for that.
- **Why:** while reading as, `request.state.user` is the guardian and the scope
  user is the reader. Nothing fails when the wrong one is used: the same item
  exists for both, so the write lands on the other person silently.
- **Evidence:** managed readers, 2026-12-22 (`792a5ba0`, `5e49a738`,
  `e6cee986`, `f0218b02`). Recon found audit columns and `_sees_private`
  reading the scope user before T6 moved them; the T8 walk found three
  Hardcover routes mixing the two ids.
- **Verify:** `python -m pytest tests/test_acting_scope.py tests/test_reading_as_follows.py tests/test_reading_as_ui.py -q`
- **Status:** pinned for every site the T8 walk classified. A new site needs
  its own row in `tests/test_reading_as_follows.py`. To tell the actor from
  the scope user in a test, delete the reader mid-session: a route that
  re-checks the wrong id then answers `UserGone`.
- **The one writer that names its reader:** `finish_together` opens
  `acting_scope(reader, actor)` for each person ticked, so who it offers follows
  the actor even while reading as somebody.

## G275 — When you change the SQL text of a read `check_items_live.py` allowlists

- **Rule:** re-key its allowlist entry to the new text in the same commit,
  including when you only swap a hand-written subquery for a constant such as
  `household.SCOPE_USER_SQL` (key on the f-string's rendered text).
- **Why:** the allowlist matches each read by its literal SQL. A purely
  mechanical rewrite makes `make check-deleted` fail on a read that is still
  correct.
- **Evidence:** `services/archive_export.py:126`, `:253`, managed readers T8
  (`e6cee986`), 2026-12-22.
- **Verify:** `make check-deleted`
- **Status:** documented; the lint itself reports the mismatch.

## G300 — When a form removes an old message before it shows the next one

- **Rule:** test the second refusal, not only the first, with the button at the
  lower edge of the sticky bar. After settle, measure the message and the button
  together against `[data-top-bar]` and the bottom of the window.
- **Why:** the first message pushes the button down. The second takes the first
  one's place, so the button does not move, `scrollIntoView({block: 'nearest'})`
  on it does nothing, and the message stands under the bar (G285).
- **Evidence:** the Audiobookshelf and vision cards, 2026-12-24: the second
  message began at 13 to 29 px under a bar that ends at 57 px, at 390 and at
  1280 px.
- **Verify:** `python -m pytest tests/e2e/test_settings.py -q -m e2e -k "at_the_window_edge or shows_why_above_save"`
- **Status:** pinned on seven cards that carry `data-keep-edits`; the key cards share their code.

## G301 — When a provider's answer supplies evidence for a duplicate check

- **Rule:** the check under the insert lock must still find every item that the
  check before the lookup would have found. New provider fields may find more,
  but may not rule out an item found without them. Test with a looked-up author
  who matches neither stored item, with the item there early and late.
- **Why:** a search's guess can turn a skip into an insert only when the item
  arrived during the lookup, so the result depends on timing, and a test with
  the item in place from the start stays green.
- **Evidence:** Photo Intake, 2026-12-24. Two items with one title and a photo
  without an author gave two or three items, depending on when they were added.
- **Verify:** `python -m pytest tests/test_add_paths_holder.py -q -k "neither_of_two_books or hide_the_only_item"`
- **Status:** pinned for Photo Intake by those two tests.
- **Exception:** the question under the catalogue's title
  (`other_editions=False`) stays strict. That title comes from the lookup too,
  so its author may rule an item out.

## G302 — When a guard is built on `title_key`

- **Rule:** run the volume pairs of `tests/test_title_scripts.py` through the
  guard itself, both ways round, and add a longer title for each kind of volume
  mark. For a guard that asks whether a title has words of its own, compare each
  volume with the **bare** title too. For one that takes equal numbers for one
  volume, add an edition ("2nd Edition") on both sides and opposite "Volume Two".
- **Why:** the key can be right and the guard still wrong. A guard that splits
  the title first can drop a sign the key keeps (㊤). A guard that counts shared
  words lets one differing volume mark be outvoted in a long title. And
  `subtitle_text` keeps the "book" of "Book the First" as a word, which two such
  volumes beside each other do not show. `subtitle_numbers` reads the 2 of "2nd
  Edition" too; `_volume_numbers` does not.
- **Evidence:** 2026-12-24: `synopsis._title_close_enough` accepted 上 for 下
  while every key test was green. 2026-12-28: plan review of
  `photo-wish-named-like-its-series` (codex-R1, `89e68672`), and its diff review: a
  shared edition number bought the wrong wish.
- **Verify:** `python -m pytest tests/test_synopsis.py tests/test_title_scripts.py tests/test_title_match.py -q -k "TitlesInEveryScript or gives_no_synopsis or OnlyTheFirstTitleGoesOn"`
- **Status:** pinned for `synopsis.usable_answers`, for its word rule, and for
  `title_match.only_first_goes_on` and `name_one_volume`.

## G303 — When a test changes an item to another type

- **Rule:** give the item its barcode, and check that it still has it after the
  change. A type change keeps `upc`, and the scan's first check matches on the
  barcode before any type-specific code runs. For music, tell a retyped item by
  its `music_releases` row, not by the release id: `music_catalog.save_release`
  clears the id once the disc is filed again.
- **Why:** a retyped item seeded without a barcode skips the early check of
  `items_common._scan_upc`, so the test passes while the real scan still answers
  with the old item.
- **Evidence:** 2026-12-24: scanning a CD's own barcode marked the book it had
  become as bought and filed no CD. The scan test had seeded no barcode.
- **Verify:** `python -m pytest tests/test_scan_music.py -k its_own_barcode -q`
- **Status:** documented.

## G304 — When a centred dialog holds text that is translated

- **Rule:** give the card `max-h-[calc(100dvh-2rem)] overflow-y-auto`, and test a
  long one by itself on a short screen in German.
- **Why:** a `fixed inset-0 flex items-center justify-center` overlay centres its
  card, so a card that is too tall runs off both edges with its title and its
  close button, and the page behind cannot scroll it back.
- **Evidence:** 2026-12-24: the TMDb help in Settings fitted in English and not in
  German at 320x610. The page walk in `test_responsive.py` opens no dialog.
- **Verify:** `python -m pytest tests/e2e/test_responsive.py -q -m e2e -k dialog`
- **Status:** pinned for the two longest of the six dialogs in Settings.

## G305 — When several records of one file compete for a new identifier

- **Rule:** let a record claim an identifier only if it could be written, asked
  with the same check the import uses. There are two ways to write one: a new item,
  and an update of the item that another identifier found. Ask for both. Settle a
  live record and its deleted twin before any claim, by reading all records first,
  never by their order in the file, and with the same question.
- **Why:** the pairing decides every repeat before the first insert. A record that
  is refused later leaves its claim behind, and the good record after it is dropped.
  A deleted twin that comes first gives a live book its old details.
- **Evidence:** 2026-12-25, at `787e4ede`: a record with bad `copies` before a good
  one of the same ISBN added no book, and a deleted record's title and publisher
  were written over a held book. 2026-12-26, at `64c92ed0`: a record matched by its
  barcode wrote the ISBN, and the preview still listed the next record of that ISBN as
  new. With bad `copies`, which an update never reads, a deleted twin went first and
  the live book lost its update.
- **Verify:** `python -m pytest tests/test_archive_isbn_forms.py -q -k "gives_the_details or cannot_be_added or barcode_match"`
- **Status:** pinned for the portable archive. A record that passes the check and
  then fails in the database still keeps its claim.

## G306 — When answers to several requests set one message about the session

- **Rule:** order them by when the requests went out. Count the refusals of every
  kind together (signed out, and open for another person or library), note the
  count when a request is sent, and let its good answer clear the message only if
  the count has not moved since.
- **Why:** the answer that arrives last is not the newest fact. A good answer to a
  request from before the sign-out took away the only sign-in link that keeps the
  page, beside scans that were still not sent.
- **Evidence:** 2026-12-25, at `787e4ede`, in `static/js/scan-queue.js` with storage
  refused, on Scan and Shelf Fill.
- **Verify:** `python -m pytest tests/e2e/test_scan_queue.py -q -m e2e -k late_answer`
- **Status:** pinned for the scan queue.

## G307 — When a native checkbox saves through a deferred Alpine listener

- **Rule:** render a switch that saves on change with the plain `disabled`
  attribute beside its `:disabled` binding. Alpine removes it when it binds the
  box, so the box shows the saved state and cannot be changed before then.
- **Why:** a browser toggles a native checkbox at once. A listener attached
  afterwards gets no change event for that click, so the box can say sharing is
  off while the server still shows the name.
- **Evidence:** `finished-by`, 2026-12-25 (`0550241e`). An early click left an
  empty, enabled box, no POST and a saved value of 1.
- **Verify:** with the setting on, hold `**/alpinejs-csp-*.min.js` with
  `page.route`, open the page with `wait_until="commit"` and expect the box
  checked and disabled. Release it, untick, and expect one POST and an empty box
  after a reload.
- **Status:** enforced for the sharing switch by
  `tests/e2e/test_account_page.py::test_the_box_waits_for_its_script`.

## G308 — When a progress stream can skip a write after a successful lookup

- **Rule:** give an answer that cannot be applied to the current row its own
  status, apart from an answer that holds nothing. Assert the status shown
  together with the final database state.
- **Why:** a correct fill-only guard refuses the stale write while the loop still
  sends its default "no series". A test that reads only the database passes.
- **Evidence:** `660b2a34`, 2026-12-25, the lookup of missing series. A book that
  got a series by hand during its lookup stood as "no series" in the details.
- **Verify:** in `backfill_series_stream` (`app/routers/hardcover.py`), remove the
  line that sets `status = "skipped"`, then run
  `python -m pytest tests/test_series_backfill.py -q -k "entered_before or changed_during"`:
  four tests fail.
- **Status:** pinned for the series lookup by those tests.

## G309 — When a matcher starts to read a number it did not read before

- **Rule:** check what the new number now hides. Where a key is "the numbers of
  this field, or else of that one", a number found in the first field stops the
  second from being read. Pair the fields in the tests, and give the callers that
  ask "is there a second volume?" the same evidence as the matcher.
- **Why:** reading "Part One" as 1 made "Saga: Part One" with the subtitles
  "Volume 1" and "Volume 2" one volume, though every test of one field was green.
  Import library then never added volume 2, and a removed format link came back.
- **Evidence:** 2026-12-25, at `65464025`, in `title_match.subtitle_numbers`.
- **Verify:** `python -m pytest tests/test_hardcover_import_selection.py tests/test_abs_links.py -q -k "stored_volume or of_a_part or part_alone"`
- **Status:** pinned for Import library and the format links.

## G310 — When search is the only way past a limit

- **Rule:** let the search read every field that tells two rows apart on screen,
  the volume number included. Test it with one row more than the limit, all with
  the same title, author and series, and look for the last one.
- **Why:** a list that says "Showing 50 of 312. Search to find the others." keeps
  its promise only if a narrower search exists. The volumes of a long series often
  share title, author and series, so no words could reach the later ones.
- **Evidence:** the trip list at `4c0d08ff`, 2026-12-25: with 51 volumes named
  alike, volume 51 could not be put on the list. Fixed in `3c14c94c`.
- **Verify:** in `_FOUND` (`app/services/trip.py`), remove the line with
  `series_position`, then run
  `python -m pytest tests/test_trip.py -q -k by_its_number`: it fails.
- **Status:** pinned for the trip list by that test. Books that are alike in the
  number too, or have none, still share the limit.

## G311 — When independent rows each send a shared total out of band

- **Rule:** do not take the last answer to arrive for the newest. Decide whether
  the total may lag, write that down, and let nothing that matters depend on it.
  To see it, hold three answers and release them in reverse.
- **Why:** each total was right when it was read. Released in reverse, the oldest
  is drawn last and stays until the next press or a reload. With two answers it is
  one behind, which looks like a rounding fault; with more it is further off.
- **Evidence:** 2026-12-25, the trip list: three ticks, all shown and saved, beside
  "1 of 3 packed". Accepted there: the boxes are what a person packs by, and each
  one shows its own stored state.
- **Verify:** `grep -n "hx-swap-oob" app/templates/fragments/trip_progress.html`
  still finds the count, and no script reads `#trip-progress`:
  `grep -rn "trip-progress" static/js` finds nothing.
- **Status:** documented. Accepted for the trip list; revisit when somebody
  reports a wrong count.

## G312 — When a browser test measures a page that has more than one view

- **Rule:** prove that the view is on the screen before you measure it. Browse keeps
  "list" in local storage, not in the address. Click `view-list` inside an
  `expect_response` for `/api/search`, then wait for `#item-grid tr[data-item-id]`.
  Use a new browser context for each run. For a measurement, name texts that must be
  among those measured.
- **Why:** a sweep that waits for "a card" is just as green on the grid, so the list is
  never measured. In the same way a part that is still fading in is skipped, and a
  sweep that measured nothing finds no fault.
- **Evidence:** 2026-12-25, `tests/e2e/test_theme_contrast.py`: the plan's first
  version of the list step passed on the grid. Later the sweep skipped each select with
  a blank value, and once a log that was still opening.
- **Verify:** in `tests/e2e/contrast.js`, put `e.value` in place of the select's option
  text, then run `python -m pytest tests/e2e/test_theme_contrast.py -q -m e2e`: it fails.
- **Status:** pinned by the `shows` lists and the planted texts in that file.

## G313 — When you write a colour

- **Rule:** name a colour of the one list in `static/css/input.css`: a `shelf-*` class,
  or `var(--shelf-…)` in a style or an SVG. A new colour gets a light and a dark value
  there. To show that something is done or less important, use `text-shelf-muted`,
  never `opacity-*` on its text. Text on `bg-shelf-error` is `text-shelf-bg`: that fill
  is light in the dark theme, and the lint refuses white on it.
- **Why:** you see only the theme of your own device, so a fixed colour looks right to
  whoever writes it. `make check-colours` refuses fixed colours and faded text classes,
  but it cannot see an `opacity-60` on the element around the text.
- **Evidence:** 2026-12-25: 138 places on the tree before the light theme. The trip list
  then arrived with packed rows at `opacity-60`: the lint was green, and the author's
  name stood at 2.88:1 in light, where 4.5:1 is the least.
- **Verify:** `python scripts/check_colours.py` is clean, and
  `python -m pytest tests/e2e/test_theme_contrast.py -q -m e2e` passes.
- **Status:** fixed colours are pinned by the lint; fading only on the pages of the sweep.

## G314 — When a test checks a message about one of something

- **Rule:** compare the whole message (`to_have_text`, or `==`). Where a container
  holds several toasts, find the one with the exact text.
- **Why:** the singular begins the plural. An assertion that "Updated 1 item" is
  contained also passes on "Updated 1 items", the very fault it is there for.
- **Evidence:** 2026-12-25, at `2c1e2534`: with the plural forced, the Disc Formats
  and Photo Intake browser tests stayed green. Fixed in `ac66bff1`.
- **Verify:** `grep -rnE 'to_contain_text\("[A-Z][a-z]+ 1 item"' tests/e2e` finds nothing.
- **Status:** documented; no lint looks for it.

## G315 — When a translated text gets a second form for one case

- **Rule:** a new msgid starts empty in every language. Before the commit, carry the
  words of the old text over to the new one in each language that had it, and render
  the special case in those languages.
- **Why:** gettext falls back to English for the whole sentence. The new form was
  made because one word in it was English, and only German was filled, so Italian,
  French and Chinese readers lost a line that had been theirs.
- **Evidence:** 2026-12-25, at `2c1e2534`: `%(type)s via manual` beside
  `%(type)s via %(source)s`. Fixed in `aba595ed`. A comparison of filled entries by
  msgid does not see it, because no filled entry was lost.
- **Verify:** `python -m pytest tests/test_messages_items.py -q -k whole_in_every_language`
- **Status:** pinned for that line only.

## G320 — When a matcher's "yes" becomes "cannot tell"

- **Rule:** find what the old "yes" won against. Where a caller lets "yes" stand
  alone and picks among the rest, a pair that moves to "cannot tell" starts to
  compete with items it used to beat. Run the old and the new choice over the same
  random sets of three to five items, and read every item only the new one takes.
- **Why:** a table of pairs has two books in it, so it cannot show this. All pairs
  were right when "One Piece: Volume One" went to an older bare "One Piece",
  although "One Piece: Volume One: Romance Dawn" was there too.
- **Evidence:** 2026-12-25, `routers/hardcover._of_the_same_volume`, when the words
  of a subtitle were added to its numbers: 80 pairs and every run agreed with the
  plan, and 60,000 random sets showed it.
- **Verify:** `python -m pytest tests/test_hardcover_import_selection.py -q -k with_more_words_wins`
- **Status:** pinned for Import library by that test. The format links have no
  such choice: each pair is judged alone.

## G321 — When a word rule drops a number or an edition

- **Rule:** drop only the number or the edition, and keep what is written against
  it. Test each closed list with a name in front of its entry and no space, in
  Japanese or Chinese.
- **Why:** `title_key` removes brackets and does not put a space there, and Chinese
  and Japanese use none. So "黒暗森林（新装版）" is one word that ends in an edition,
  and "1月物語" one word that starts with a number. A rule that drops such a word
  drops the name, and two books with the same edition become one.
- **Evidence:** 2026-12-25, `title_match._text_words` at `0a9cdddf`: every pair with
  a space was right. In 30,000 random sets of Japanese titles, Import library took
  an item with another name about 4,100 times, and none after the fix.
- **Verify:** `python -m pytest tests/test_title_match.py tests/test_hardcover_import_selection.py tests/test_abs_links.py -q -k "that_name_a_book or written_against"`
- **Status:** pinned for the rule, Import library and the format links.

## G326 — When an answer names the next row of a list

- **Rule:** let the page say which row comes next, from the loop that draws it, and send
  that with the press. The server looks it up in the new list and falls back to the first
  row, then to the heading. Do not work it out from the ids ("the first one greater").
- **Why:** a list built by grouping keeps the place of the first entry of a group and may
  carry the id of the last one. After scans A, B, C, B an audit shows entries 1, 4, 3.
- **Evidence:** plan review of `defect-sweep-2026-12p` (codex-R1): "greater than 4" would
  have sent the focus back to A.
- **Verify:** `python -m pytest tests/test_audits_actions.py -q -k next_line`
- **Status:** pinned for the audit report.

## G327 — When a scan card holds a form of its own

- **Rule:** before you change where a scan card's inner form sends its answer, follow
  its `hx-include`, `hx-target` and `hx-select` on **every page that can show the
  card** (Scan and Shelf Fill), and with **two cards** of the same code on the page.
  Name nothing inside such a card by `id`: use `closest …` and `find …`.
- **Why:** two unconfirmed cards of one barcode can be on the page at once. An `id`
  finds the first, so a search fills the older card, and a label focuses its field.
  Nothing raises, and a test with one card passes.
- **Evidence:** `feat/magazine-confirm-in-place`, 2026-12-26 (`4d46f6d8`). The magazine
  card's results slot was `#periodical-assisted-<code>`, and its refusals were sent
  there with `HX-Retarget`.
- **Verify:**

```bash
grep -n "test_two_cards_of_one_barcode_keep_to_themselves" tests/e2e/test_scan_magazine.py
grep -c ' id="' app/templates/fragments/periodical_scan_result.html   # 0
```

- **Status:** documented, and held by that test for the magazine card.

## G330 — When a script submits a form from inside that form's submit event

- **Rule:** do not dispatch `submit` on a form (`htmx.trigger(form, 'submit')`) while
  the browser is still sending that form's own `submit` event. Do it in a new task:
  `setTimeout(send, 0)`. A microtask is still too early.
- **Why:** Firefox drops the second event without an error. Chromium delivers it. The
  browser suite ran in Chromium only then, so it stayed green.
- **Evidence:** the scan queue (`b02970dc`) did this. From 0.148.0 on, no typed or
  scanned code went out in Firefox, and only a test drive with Firefox found it
  (2026-12-27, plan `scan-page-other-buttons`).
- **To check in Firefox:** `python -m playwright install firefox` once, then
  `make test-e2e-firefox` for the tests marked `firefox`, or
  `E2E_BROWSER=firefox python -m pytest <file> -q -m e2e` for any other.
- **Verify:** `python -m pytest tests/e2e/test_scan_queue.py -q -m e2e -k inside_the_submit`
- **Status:** pinned for the scan queue, by a page script that drops a nested submit
  as Firefox does, and by the scan tests that run in Firefox itself every night
  (`nightly-e2e.yml`, job `firefox`).

## G331 — When a test is red on GitHub only

- **Rule:** look for what differs between the runs before calling it chance, and
  take the difference out of the test:
  - **SQLite.** GitHub's runners have 3.45.1. A query plan can differ there:
    `make test-sqlite` runs the plan tests on that version.
  - **The speed.** Wait for the thing itself (a toast, a request that has ended),
    never for a drawn frame or an idle network after a press. Six times slower:
    `ctx.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": 6})`.
  - **The input.** A port or a row id in a picture gives another picture on every
    run, and ZXing cannot read about one good code in forty. Store a fixed address.
  - **An idle connection.** uvicorn closes one after 5 s, and Playwright's own
    client (`route.fetch`) can reuse it at that moment: "socket hang up". The
    browser suite's server keeps idle connections for 120 s.
- **A job that never ends can be a red test.** `assert` on two long, different
  texts makes pytest compute their difference, which takes minutes for each
  translation catalog. Compare first, then `pytest.fail` with the first line that
  differs (`tests/test_i18n_writer.py`). Pull request #351 met this.
- **Why:** each of the four causes came once in many runs, so running it again made it green
  and hid the cause.
- **Evidence:** four such failures in public CI, seen in December 2026; plan
  `tests-that-fail-only-on-github` (2026-12-29). The toast and order
  tests then passed 20 times in a row, also in a slowed browser. The label tests
  passed 19 of 20: once this PC's network changed after the code had been read
  (`net::ERR_NETWORK_CHANGED`).
- **Verify:** `make test-sqlite` passes, and
  `grep -n "timeout-keep-alive" tests/e2e/conftest.py` finds the server's option.
- **Status:** documented.

## G332 — When a form that was saved can be saved a second time

- **Rule:** after a save, bring the hidden fields that describe the drawn page
  (`drawn_empty`, `original_rating`, `original_visibility`, `drawn_media_type`) in
  line with what was sent. Use the sent values: the person may have typed since.
- **Why:** the route drops a blank in a field that was drawn empty, so that a stale
  form erases nothing. When the page stays after a save, the list still names the
  fields the save filled, and clearing one of them is dropped without a word.
- **Back does it too:** the page is drawn afresh, and the browser then fills the visible
  fields with what they held. A field that the save changed on the server (the location
  after Returned) has to be kept out of that: `autocomplete = 'off'` on that one field,
  set after the save. On the whole form it would lose typed text at every Back.
- **Evidence:** diff review of `defect-sweep-2026-12s` (2026-12-29): a note that was
  saved and then cleared stayed. `redrawSavedForm` in `static/js/item_edit.js`.
- **Verify:** `python -m pytest tests/e2e/test_item_edit_refused.py -m e2e -k filled_in_by_a_save`.
- **Status:** documented.

## G333 — When pytest ends with "no active workers" and no failed test

- **Rule:** run the last test file again with `-n 0`. A failure message that holds
  half a surrogate pair cannot be sent from an xdist worker, so the worker dies.
- **Why:** the run ends with exit code 3 and a line such as "62 passed", which looks
  like a broken setup and not like a red test.
- **Evidence:** `tests/test_scan_surrogates.py` while its fix was missing (2026-12-29).
- **Verify:** remove `drop_surrogates` from the scan and run that file with `-n 2`.
- **Status:** documented.

## G334 — When a script listens to the submit of a plain POST form

- **Rule:** `evt.defaultPrevented` does not mean that the form stays. `csrf.js` cancels every
  plain POST submit, asks `/api/page-check`, and sends the form with `form.submit()`, which
  raises no second event. Listen to `shelf:form-held` (taken) and `shelf:form-kept` (stays).
  Test with a real press on a POST form; a GET form goes the normal way.
- **Why:** the busy state of #361 worked for the search, a GET form, and never for the five
  POST forms. Every test was green, because they all used the search.
- **Evidence:** test drive of 0.167.0 (2026-12-29), `tests/e2e/test_music_busy.py`.
- **Verify:** `python -m pytest tests/e2e/test_music_busy.py -m e2e -k post_form`.
- **Status:** covered by that test for the Music forms.

## G335 — When Hardcover's `book.compilation` or `contributions` is read

- **Rule:** ask for `contribution` (the role) with every `contributions` row, and for `details`
  with every `book_series` row. `_author_names` and `_is_collection` in `services/hardcover.py`
  read them; do not read either field anywhere else.
- **Why:** the people list holds translators, narrators and editors beside the author.
  `book.compilation` is true by mistake on some single books, and `book_series.compilation` was
  false on every row, real omnibus editions included. `details` tells them apart: "1" or "1-2".
- **Evidence:** one live query on 2026-12-29 for "Wayward Children" (#355): the English first
  volume, with 1,694 readers, was dropped, and a Spanish edition with 14 took its place.
- **Verify:** `python -m pytest tests/test_hardcover_roles.py -q`.
- **Status:** covered by that file.

## G336 — When a scan gets a new way to file an item, or `scan_isbn` a new caller

- **Rule:** a function that files what a scan found asks `scan_check.active(request)` before its
  first write, and answers with `scan_check.answer` (or `held`, for an item found before the
  lookup). Give it a row in `_filers()` and in `KINDS` of `tests/test_scan_check.py`. Only
  `items.scan_isbn` may call `scan_check.start`, and a caller that cannot show the card (Shelf
  Fill, the API) does not pass `check`. Declare it `Annotated[str, Form()] = ""`: with
  `= Form("")` a direct call gets the Form object, which counts as true.
- **Rule:** a filing function's arguments are in tickets signed up to two hours ago, also across
  an upgrade. When you rename or remove one, or change what one means, change the key's label in
  `services/scan_check.py` too, so that an old ticket is refused and not read wrongly.
- **Why:** without the stop the item is filed although "Check before adding" is on, and no error
  says so.
- **Evidence:** built for #340 on 2026-12-30. The barcode checks in `items_common._scan_upc` and
  `periodicals.render_scan_candidate` bought a wish before any lookup, so both needed the stop.
- **Verify:** `python -m pytest tests/test_scan_check.py -q -k "writes_nothing or files_at_once"`.
- **Status:** covered by that file, for the kinds it lists.

## G337 — When a new writer sets `items.series_name`

- **Rule:** choose its `joins=` value (`services/series_defaults.py`). A book that joins a
  series gets the tags of the series, and its default location when it is owned and has none; a wish gets that when it is bought. `AUTO` is the default and leaves out a tag that a person
  removed from that book; `SYNC` is `AUTO` for a server whose records are files, and gives
  no default location; `BY_HAND` is for a person who puts this book in the series;
  `NOT_A_JOIN` is for a record that brings its own tags. A raw `UPDATE` skips the rule, so it
  calls `joining` before and `joined` after, as the rename does. Code that describes the
  copy of a book it just inserted uses `item_copies.describe_first_copy`, not `add_copy`: the
  default location may have made that copy already.
- **Why:** a sync that passes `BY_HAND` brings back tags people took off. An import that passes
  nothing adds tags the source did not have. A location makes a physical copy (G96), so a
  synced audiobook would get one, and a LibraryThing row would get two.
- **Evidence:** #342 (2026-12-30), `docs/architecture.md` under *Tags*.
- **Verify:** `python -m pytest tests/test_series_join.py -k not_automatic -q`.
- **Status:** covered by that test, which lists every caller that is not automatic.

## G338 — When a message must be heard by a screen reader

- **Rule:** use `showToast`, a `data-announce` mark or `shelfAnnounce`
  (`static/js/announce.js`). Do not add a live region of your own, and do not put
  `role="status"` or `role="alert"` on an element that is hidden while it is empty.
- **Rule:** in a browser test, read the regions through a recorder that is there before the
  page (`_RECORD` in `tests/e2e/test_announce.py`): a text leaves its region after 7 s.
- **Why:** each of these looks right in the markup and says nothing. A region behind an open
  modal `<dialog>` is inert. A region shown and filled at once is often missed. A region that
  gets the same text again has not changed, so a second refusal is silent. A mark speaks when
  the text is *written*, so a script that writes the same words on every keystroke repeats
  them: write only when they change, as Store Mode's title search does.
- **Evidence:** built 2026-12-30. The update dialog's error had a role and was hidden while
  empty, and its second refusal swapped in the same words.
- **Verify:** `python -m pytest tests/e2e/test_announce.py -m e2e -q -k "dialog or twice"`.
- **Status:** covered by that file and `tests/test_announce.py`. No test uses a screen reader.

## G339 — When code sets `items.owned` to 1

- **Rule:** if the app concludes it (a scan, a shelf, a restore, a sync), ask
  `borrowings.open_loan(db, item_id)` first. A borrowed item stays not owned, and the
  result says from whom it is. If a person says "it is mine", write through
  `item_write.update_item_fields`, which ends the open loan. Do not write `owned` with a
  raw `UPDATE`.
- **Why:** a borrowed book is often on the wishlist too, and "you hold it, so you bought it"
  is wrong for it. It would enter the valuation and leave the list of what must go back.
- **Evidence:** built for #368 on 2026-12-31. The Add scan, the add of a row in Trash and two
  places in Shelf Fill each set `owned` by their own code.
- **Verify:** `python -m pytest tests/test_borrowings.py -q -k "scan or shelf_fill or trash or bulk or csv"`.
- **Status:** covered by that file, for the roads it names.

## G340 — When a secret goes into an HTTP header

- **Rule:** send the request through `outbound.fetch` / `fetch_capped`, or ask
  `sendable.problem(key)` before you build the header, and show its sentence. Never put the
  text of an `httpx` error into an answer or a log line.
- **Rule:** test it over a real connection (the `wire` fixture in
  `tests/test_unsendable_keys.py`). `respx` and `MockTransport` check no header, so there a key
  with a line break looks fine.
- **Why:** `httpx` raises `LocalProtocolError("Illegal header value b'Bearer …'")`, with the
  whole key. `except httpx.HTTPError` catches that one, but a curly quote in the key is a
  `UnicodeEncodeError`, which it does not catch. `InvalidURL` for a proxy address with a `/`
  in its password quotes half the password, and so does the `ValueError` *behind* it.
- **Evidence:** reproduced 2027-01-01. A scheduled Audiobookshelf sync wrote the token into
  `log_entries` at every failure, and the IGDB test put the client ID on the page.
- **Verify:** `python -m pytest tests/test_unsendable_keys.py -q`.
- **Status:** covered by that file for the services it names. `log_handler.quiet_http_errors`
  is the last line for the log, and there is none for an answer.

## G341 — When a unit test passes but ends with "asked for outside hosts"

- **Rule:** give the test a stand-in for that service. Do not catch or allow the call.
- **Why:** most provider clients turn every error into "no answer", so a test that asks a real
  service passes with the network and without it. It is slow, it uses somebody's quota, and
  it stops testing what it says when the service answers something else.
- **Evidence:** when `tests/offline.py` was built on 2027-01-01, 18 tests in eight files asked
  the Cover Art Archive, Open Library, Google Books, Amazon, TMDb, ISBNdb and GameUPC.
- **Verify:** `python -m pytest tests/test_offline.py -q`.
- **Status:** the guard covers every test in `make test`, threads and workers too. It does not
  see a child process.

## G342 — When a detail is read from an Open Library search

- **Rule:** take everything that belongs to an edition (ISBN, publisher, year, language, cover)
  from `editions.docs[0]`. The same fields of the work are pools over all its editions, and the
  first entry of two pools is of two editions. `number_of_pages_median` is no edition's number.
- **Rule:** keep `isbn=*` in a search whose ISBN is stored or offered. Without it Open Library
  prefers a scanned edition, often one from before ISBNs.
- **Why:** "Dune" gave the ISBN of a Berkley edition of 1978 beside the year 1965, and "Dune
  Messiah" the ISBN of an Ace edition of 1987 beside the publisher "Ithaki Yayinlari" and 1969.
- **Evidence:** eleven searches on 2027-01-01. For 60 works by Agatha Christie the edition had an
  ISBN in 26 without `isbn=*` and in 60 with it, in the same order. The API page does not
  mention the parameter. An edition has no field for its pages.
- **Verify:** `python -m pytest tests/test_one_edition.py -q`.
- **Status:** the recorded answers are in `tests/fixtures/openlibrary_search_*.json`. Nothing
  notices when Open Library stops reading `isbn=*`; then hits lose publisher and year, or the
  second search answers.
