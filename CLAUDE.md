# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

Shelf — a self-hosted home library catalog. FastAPI + SQLite (raw `sqlite3`, no ORM) backend; server-rendered Jinja2 + HTMX + Alpine.js (CSP build) + Tailwind frontend. Single Docker container, HTTPS with self-signed certs, AGPL-3.0.

Known traps live in `GOTCHAS.md` — check it before touching migrations, Alpine components, or anything it triggers on.

## Commands

Run all `make` targets from inside this directory (`cd shelf && make ...`, never `make -C shelf` — some targets use git commands that break).

```bash
make setup                 # one-time: dev deps + npm (tailwind) + Playwright Chromium
make test                  # unit/integration tests — quiet + parallel (excludes tests/e2e/)
make test-fast             # re-run only last run's failures (--lf, serial)
make test-verbose          # per-test roll-call, for humans
make test-cov              # unit suite + line coverage of app/ (missing lines per file) — reports, never gates
make test-e2e              # Playwright E2E, serial (~50 min; CI runs it whole each night, and in six slices, E2E_SHARD=I/6, on a push or PR) — spins up its own server, no dev server needed
make test-e2e-par          # the same suite on 8 workers (~7 min) — boundary, final and release runs use this
make test-contract         # live UPC Item DB contract check — run at release, never on a gate
python -m pytest tests/test_items.py::test_name -v           # single unit test
python -m pytest tests/e2e/test_scan.py -v -m e2e            # single E2E file
make css                   # rebuild committed Tailwind stylesheet + restamp SW_VERSION (required after template/JS changes; right on a monorepo branch, refused on a GitHub PR)
make check-csrf            # lint: raw fetch() calls must send X-CSRF-Token; event streams open through shelfStream()
make check-base-path       # lint: every emitted URL carries SHELF_BASE_PATH — {{ base_path }}/… in templates, shelfUrl('/…') in JS
make check-colours         # lint: every colour follows the light and the dark theme — shelf-* classes, var(--shelf-…) in a style or SVG
make check-deleted         # lint: every tenant read goes through its scoped *_live view; writes to a household table carry household_id
make check-alpine          # lint: templates stay compatible with Alpine CSP build
make check-sw-version      # lint: SW_VERSION matches the precache digest (generated, never hand-edited)
make i18n                  # extract marked strings into every .po and compile the .mo (commit both here; a GitHub PR carries the .po only)
make check-i18n            # lint: every marked string is in each .po, no bare %, .mo current (stale .mo advisory on a PR build); no unmarked text or raw media type in a template or toast
make badges                # restamp README's test-count badges (generated — run after adding/deleting tests); refuses a fall of over 5%, SHRINK=1 accepts one
make check-badges          # lint: README test-count badges match what pytest collects, and neither suite lost over 5%
make check-tests           # lint: test conventions — app.main import isolation, CSP-safe waits, page guards, no networkidle wait after a click, no assertion that is always true
make check-ruff            # lint: ruff (E9 + F — unused imports/variables, redefinitions, syntax errors)
make checks-fast           # instant offline lints (secrets, csrf, colours, alpine, sw-version, tests, ruff, badges, workflows, Docker Hub text) — the inner-loop target
make checks                # everything, incl. network check-lock + check-lock-selftest + pip-audit + licenses + check-base-image + check-actions — before a release
make lock                  # regenerate the hashed requirements*.txt locks from requirements*.in (generated — never hand-edit a .txt)
make lock-upgrade          # same, taking new versions of indirect dependencies on purpose
make check-lock            # lint: the committed locks, hashes included, are what make lock produces (needs the package index)
make check-lock-selftest   # lint: proves check-lock fails on an invented hash (needs the package index)
make pin-base              # refresh the Dockerfile's python base-image digest pin to the tag's current one (needs Docker Hub)
make check-base-image      # lint: the Dockerfile's base-image digest is the tag's current one; red -> make pin-base (needs Docker Hub)
make check-workflows       # lint: every workflow action pinned by SHA + `# vX.Y.Z`; Python/Node set once per workflow, Python = Dockerfile's; a time limit on every job
make check-actions         # lint: every pinned SHA is what its version tag points at (needs GitHub); red is a stop
make check-dockerhub       # lint: DOCKERHUB_README.md is at most 24,900 bytes (Docker Hub's text is cut at 25,000)
make dev / dev-down / dev-logs   # docker compose up/down/logs
uvicorn app.main:app --reload    # run without Docker
```

**Unit and E2E tests cannot run in a single pytest invocation** — always use the separate targets above.

### Agent-efficiency conventions

The dev loop is tuned for agent sessions, where command output is read into a context window
far more often than by a human. Keep it that way:

- **`make test` is quiet and parallel** (`-q --tb=short --no-header`, `-n auto --dist loadfile`).
  It prints failures, not a roll-call — 917 `PASSED` lines is roughly 15k wasted tokens per run.
  Reach for `make test-verbose` only when a human is reading, and `make test-fast` while
  iterating on a specific failure.
- **Run the slow things in the background** — `make test-e2e`, `docker compose build`, and
  `make release` all take minutes. Launch them with Bash `run_in_background: true` and do other
  work; the harness re-invokes on exit. Never launch in the background and then `sleep`-poll —
  the completion notification *is* the signal. **But "other work" cannot mean editing the tree
  those targets are reading.** `make test-e2e` serves the working copy through its own uvicorn,
  so a source edit landing mid-run makes the result unattributable — you can no longer tell a
  pre-existing failure from one you just caused, which is exactly what a baseline run exists to
  establish. So run the e2e suite through `.claude/scripts/run-at-commit.sh`, with the bindings'
  `<slow-suite-setup>` as `--setup`: it tests one commit in a throwaway checkout, and you keep
  editing. Run in place, it still means: edit nothing it reads until it ends.
  **Not under a headless run.** A pipeline stage (`plan-pipeline.sh`, `post-run-pipeline.sh`
  — anything driven by `claude -p`) gets no completion notification: ending the turn ends the
  process. There, run probes and test commands in the **foreground** and wait for the output.
  Measured 2026-09-01: `/impl-plan` backgrounded a pytest probe, ended its turn "until the
  notice arrives", exited 0 after 11 min with no plan written.
- **`make checks-fast` in the loop, `make checks` before a release.** The full target runs
  `pip-audit` over the network and writes dated reports into `reports/`.
- **Prefer the `gh` CLI over the `github` MCP tools here.** The release procedure in
  `../CLAUDE.md` already uses `gh` end to end, and `gh ... --jq` lets you bound the output size,
  which the MCP tools do not.
- If you add a dependency that spams warnings, silence it **by message** in a
  `filterwarnings` stanza in `pytest.ini` (add the key if absent), never by blanket
  category — a muted category hides real deprecations.

## Architecture

**`docs/architecture.md` is the authoritative description** — what each middleware
is for, the data model and table set, the metadata and cover cascades and *why*
they are ordered that way, outbound pacing, the Photo Intake flow and its stated
invariants, background tasks, security posture. Read it before designing anything
that adds a request-path stage, a background task, a service adapter, or a table;
it is also the page a design plan's `## Docs impact` must update when you do.
What follows here is only the spine you need without a read.

### Request path (app/main.py)

Middleware, outermost first — this order is load-bearing arithmetic for every new
or changed route:

`PeerCapture` (wrapping uvicorn's `ProxyHeadersMiddleware`) → `BodyLimitMiddleware` → `SecurityHeadersMiddleware` → `RateLimitMiddleware` → `AuthMiddleware` → `CSRFMiddleware`

`PeerCapture` (`app/proxy_trust.py`, pure ASGI) records the socket peer in `scope["shelf.socket_peer"]` and its trust verdict in `scope["shelf.peer_trusted"]`, then applies `SHELF_TRUST_PROXY` itself — uvicorn runs with `--no-proxy-headers`, so `request.client` is the rewritten client and never the hop that opened the socket. `AuthMiddleware` records how the user was identified in `request.state.auth_via` (`"proxy"` for the trusted proxy's header, `"cookie"`, or `None`).

`BodyLimitMiddleware` (`app/body_limit.py`, pure ASGI) answers 413 before any stage reads a body; a new upload route needs a row in its ceiling table (`tests/test_body_limit_table.py` fails without one). `CSRFMiddleware` refuses a foreign request by fetch metadata (`Sec-Fetch-Site`, else `Origin`) before its token check — a test that sends neither header sees only the token check. With `SHELF_BASE_PATH` set, `BasePathHeadersMiddleware` (`app/base_path.py`) sits between `PeerCapture` and `BodyLimitMiddleware` and prefixes redirect headers; it is not installed at the default.

Rate limiting is disabled by `SHELF_DISABLE_RATE_LIMIT` (the test fixtures rely on
it). `templates.TemplateResponse` is wrapped in main.py to auto-inject `user` and
`nav_tabs` into every template context — routes don't pass them explicitly.

### Layers — where things go

- `app/routers/` — one router per feature area (items/scan, intake, store, series, share, tags, valuation, sync, archive, …). Routes return full pages or HTMX fragments from `app/templates/`. The item routes are split four ways: `items.py` (scan, CRUD, search, bulk ops), `items_covers.py`, `items_csv.py`, `items_catalog.py` (provider search-and-add for games/books/DVDs), with shared helpers in `items_common.py`. **Import `items_common` as a module and call through it** (`items_common._save_item(...)`) — a from-import binds a copy that tests cannot patch. All four register their own router on the `/api` prefix in `app/main.py`.
- `app/browse_filters.py` — **the Browse filter set, declared once.** The `hx-include` lists in `browse.html` and `fragments/filter_counts_oob.html`, the SQL in `search_items` (including each dropdown's cross-filter counts), that route's parameters, and `static/js/browse.js` all derive from it. Add a filter by adding one `BrowseFilter(...)`, never by editing those places by hand.
- `app/services/` — external API clients and domain logic: `openlibrary.py`, `hardcover.py`, `googlebooks.py`, `igdb.py`, `tmdb.py`, `isbndb.py`, `dnb.py`, `covers.py` + `cover_queue.py`, `vision.py` + `tiling.py`, `audiobookshelf.py`, `audnexus.py` (audiobooks by ASIN), `notify.py`, `outbound.py`, `upc.py`, `national.py`, `synopsis.py`, `title_match.py`, … The **metadata and cover clients** pace their requests through `outbound.py` (per-host minimum intervals, limits in `config.py`); add a new metadata or cover source the same way rather than calling `httpx` directly. Push/sync clients (`vision.py`, `notify.py`, `audiobookshelf.py`) are user-triggered or already interval-driven and call out directly.
- `app/services/item_write.py` — **the only place that inserts a row into `items`.** Call `insert_item(db, fields)` inside an existing `with get_db()` block; it validates field names against the live table, so an unknown column raises instead of being silently dropped, and unset fields take their `SCHEMA` defaults. Never write `INSERT INTO items` anywhere else (a test enforces this). When the write claims an ISBN/UPC slot a **trashed** row still holds, `insert_item` restores that row (read the flag with `was_restored(item_id)` before transforming the id) — or, with `restore_trashed=False` for a machine sync, raises `IdentifierInTrash`; the update funnel refuses the same collision. `deleted_at` is written only by `trash_item`/`restore_item` and `item_copies.trash_copy`/`restore_copy`, and no route calls the trashing ones yet. The read side mirrors it: **every read of `items` goes through the `items_live` view, and every read of `item_copies` through `copies_live`** (`get_db()` creates both per connection; `copies_live` joins the items relation, so a copy is live only if it and its item are untrashed) — never the physical tables, which `make check-deleted` enforces for both. **Households 1a:** every view is also scoped to the connection's household (`app/household.py`; the scope is fixed when the connection opens, so `household_scope(hid)` must enclose the `get_db()` it scopes), the same lint covers every tenant table, and `insert_item` stamps the household itself — an `INSERT` into any other household table names `household_id`, and an `UPDATE`/`DELETE` on one carries `AND household_id = (SELECT household_id FROM temp._scope)`. Writes stay physical, and so do the allowlisted reads that exist to predict a UNIQUE violation, since a trashed row still holds its unique slot — plus a few that exist to *find* the row the view hides (`restore_copy`, `_reparent_copies`, the sync external-id matchers), which say so at their entry (`GOTCHAS.md` G107).
- `app/database.py` — **the `MIGRATIONS` tuple is append-only. Never modify or reorder an existing entry**; add new ones at the end. Fresh databases get the full `SCHEMA`, upgrades replay pending migrations tracked in `schema_version`, so **every schema change must be made in both places** (`GOTCHAS.md` G1). An entry may be a Python step, run by `_apply_callable` in one transaction with `foreign_keys` off and `legacy_alter_table` on; a table rebuild (a unique-key change) goes through `KeySpec` + `_rebuild_key`, never a hand-written `CREATE TABLE`.
- `app/auth.py` / `app/crypto.py` — bcrypt + JWT, roles admin/editor/viewer; API credentials stored encrypted (key at `data/encryption.key` or `SHELF_ENCRYPTION_KEY`, deliberately outside the DB).
- `data/` (gitignored) — `shelf.db`, `covers/`, `certs/`, `encryption.key`.

### Config import trap

Paths live in `app/config.py` (`DATA_DIR`, `DATABASE_PATH`, `COVERS_DIR`). `from app.config import COVERS_DIR` freezes the value at import time, which breaks test isolation — the test conftest has to hunt down stale copies. Prefer resolving via `app.config.COVERS_DIR` at call time in new code.

## Frontend constraints

- **CSP is strict**: no inline `<script>`, no `eval`. All JS lives in `static/` (vendored — never add a CDN reference).
- **Alpine is the CSP build**: expressions must be simple/parseable; nested or bracketed `x-model` bindings silently drop input — keep bindings flat (`make check-alpine` enforces).
- **Never emit a root-relative URL** (Shelf may run under `SHELF_BASE_PATH`): `{{ base_path }}/…` in templates, `shelfUrl('/…')` in JS; `make check-base-path` enforces. Server path variables stay prefix-free and the template prepends `{{ base_path }}`.
- **Name the theme's colours, never a fixed one**: `shelf-*` classes, or `var(--shelf-…)` in a style or SVG; the values are one list in `static/css/input.css`. Emphasis on a neutral surface is `text-shelf-strong`; `text-white` only on a solid coloured fill in the same class list; never fade text or colour a placeholder (`make check-colours` enforces). Browser tests get a dark device unless they ask for light.
- **Raw `fetch()` must send the `X-CSRF-Token` header** (`make check-csrf` enforces; HTMX is configured globally in base.html). An event stream opens through `shelfStream(shelfUrl('/…'))`, never `new EventSource` (same lint).
- Tailwind output (`static/css/app.css`) is built locally and committed — run `make css` after changing templates or classes. It also restamps `static/sw.js`'s `SW_VERSION` from the precache digest, so commit both; never hand-edit that constant. **Committing the build is correct on a monorepo branch and refused on a GitHub pull request** — the `generated-output` job rejects a PR carrying `app.css`, the `SW_VERSION` value, a README badge count or a compiled catalog (`app/locales/**/*.mo`), because those collide across a batch of PRs. The same holds for `make i18n`: commit its `.po` and `.mo` output here, while a GitHub PR carries the `.po` only and CI's `restamp` job compiles the `.mo` on `main`. Work here produces no `pull_request` build, so nothing changes for plan tasks, the absorb branch or a release.

## Testing conventions

- `tests/conftest.py`: an autouse fixture isolates every test into a tmp data dir; use the `client` / `admin_client` / `editor_client` / `viewer_client` fixtures (CSRF pre-seeded, rate limiting off) and `db` for direct queries. Helpers `_insert_item`, `_insert_borrower`, `_insert_location` seed data.
- E2E tests (`tests/e2e/`, marked `e2e`) use raw Playwright and launch their own uvicorn server per session.
- The README badges are the floor for both suites: `make badges` and `make check-badges` refuse a suite that lost more than 5% of its tests, on a pull request too. If they were removed on purpose, `make badges SHRINK=1` accepts the fall once.
- **E2E makes no live third-party calls.** `_boot_server`'s fixed env block
  (`tests/e2e/conftest.py`) makes the `upc_stub` server every E2E server's HTTP
  proxy, which refuses any outside host; an undeclared one fails its test at
  teardown. The stub also answers for the known providers.
  `@pytest.mark.refuses(*hosts)` declares a call a test means to have refused
  (`docs/development.md` says how to read a failure). `live` is the marker for a
  test that does call out, and such tests live in `tests/contract/`, off every
  gate target and run only by `make test-contract`.

<!-- devwf:begin -->
## dev-workflow (installed)

This project runs the **dev-workflow** pipeline. `.claude/commands/` and
`.claude/scripts/` are symlinks into a shared checkout, so the slash commands
and the chaining scripts are the same in every project that uses it. The docs
root is **`.devdocs/`** — design plans, implementation plans, reviews, triage
briefs, the playbook (`orchestration-playbook.md`), the project's bindings
(`orchestration-bindings.md`), and a `README.md` that is the folder map.
**Read `.devdocs/README.md` before touching the pipeline**; the playbook is
the methodology and the bindings resolve every project-specific fact it names.

**The stages, in order.** `/design-plan` (a DRAFT in `.devdocs/backlog/`) →
the human promotes it to `.devdocs/` (SETTLED) →
`.claude/scripts/plan-pipeline.sh <plan>` (unattended: `/impl-plan` → reviews
across vendors → `/plan-triage`) → `/run-plan` (interactive, in a session; it
needs the Agent tool) → `.claude/scripts/post-run-pipeline.sh` (unattended
diff reviews + diff triage) → `/test-drive` → `/release`. Beside the chain:
`/quick-fix` for a change whose *risk* is trivial, `/quota-route` for
deciding where a piece of work should run and whether it should run now,
`/import-docs` to sort documents that were never work out of the queue, and
occasionally `/converge` to find the item that makes the others cheap.
`/batch [N | ITEM…]` runs backlog items one at a time in one session, each to
the point the bindings' `<batch-release>` stops it; `/batch --dry-run` is the
boundary check alone. A person pauses every batch worker on the machine with
`.claude/scripts/batch-hold.sh set --until WHEN --reason TEXT`
and lifts it with `batch-hold.sh clear`. The lead may also set one, only
through its guarded form, capped, and it lifts only its own. A worker reads the
hold and never writes it. `/lead` is an optional session that supervises the
batch workers from disk; `.claude/scripts/lead-watch.sh` is its read-only watch.

**Before launching any script** (`plan-pipeline.sh`, `plan-review-multi.sh`,
`post-run-pipeline.sh`):

- Run `/quota-route <the exact invocation>`, or by hand
  `.claude/scripts/plan-budget.sh <plan>`. It reads the live quota of every
  vendor CLI and prints the exact calls per vendor with a verdict. **Every
  percentage those print is used, not remaining.** Never hand-write a vendor
  quota table.
- Review breadth follows the plan's `Weight:` — one routed reviewer for
  `light` and `standard`, every vendor only for `heavy`. Omit `--agents` and
  the scripts apply that rule; `--all` on a standard plan is a choice, and the
  script says so.
- Scripts with interactive pickers need a TTY: run them with the `!` prefix,
  or pass the plan path and flags explicitly. Exit code **3** means the chain
  suspended itself on quota; its closing block carries the exact `--resume`
  command and the time to run it.
- **A session launching one of the pipeline scripts launches it with
  `run_in_background`, then waits once.** Launch the script with
  `run_in_background`. Then run `.claude/scripts/plan-status.sh --wait` in
  the background and do nothing else for this run until it returns. Check on
  progress only with `.claude/scripts/plan-status.sh` — never `ps`, `pgrep`, a
  hand-written Monitor, or an `until` loop; the same script path runs for every
  project on this machine. When `--wait` returns the run is over, and it exits
  with the run's own code: stop any monitor or shell you started for it before
  reading the results.

**A commit may be checked before it runs.** Where `install.sh` wrote its hook
into `.claude/settings.json`, a session's `git commit` — and `merge`,
`cherry-pick`, `revert`, `am` or `rebase` — first runs
`.claude/scripts/commit-preflight.sh`. It checks the author and committer
identity against the bindings' `<commit-identity>`, and before a plain commit
in this repository it runs the bindings' `<commit-checks>`. A denied commit's
reason names what failed: fix that, then commit. Do not retry it unchanged.

**Every stage ends with a `NEXT` block** — `PROCEED`, `FIX FIRST`, or `STOP`,
then the exact next action. Follow the verb. A `FIX FIRST` that arrives after
`/plan-triage` is that stage's own verdict (amend the plan, then `/run-plan`),
not a sign that triage was skipped.
<!-- devwf:end -->
