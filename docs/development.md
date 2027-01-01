# Development

Everything here runs from inside the repository root. `CLAUDE.md` and
`GOTCHAS.md` in the repo hold the deeper, agent-oriented notes; this page is
the human quick start.

## Stack

Python 3.12 · FastAPI · SQLite via raw `sqlite3` (no ORM) · Jinja2 · HTMX ·
Alpine.js (**CSP build**) · Tailwind CSS (built locally, committed) · pytest
+ Playwright. One container, no other services.

## Setup

```bash
git clone https://github.com/dgahagan/shelf.git && cd shelf
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
make setup            # dev deps, npm (tailwind), Playwright Chromium
```

`requirements.txt` and `requirements-dev.txt` are **generated, hashed locks** —
every package, direct and indirect, pinned with its hashes, so `pip` refuses
anything that does not match. Edit dependencies in `requirements.in` or
`requirements-dev.in`, never in a `.txt`, then run `make lock` to regenerate
both locks; its diff is what a reviewer reads. `make lock-upgrade` takes new
versions of the indirect dependencies on purpose. CI's `make check-lock` fails
a pull request whose `.in` change was not relocked, and it also checks every
`--hash=` line against the package index. It can therefore fail on a pull
request that changed no dependency, when PyPI adds a file to a version that is
already pinned. `make lock` is the repair in every case.

## Run it

```bash
# Docker, same as production (uses docker-compose.yml — dev defaults:
# port 18889, ./data-dev, host networking):
make dev              # docker compose up -d --build
make dev-logs
make dev-down

# Or bare uvicorn with a local data dir (plain HTTP on :8000):
DATA_DIR=./data-dev uvicorn app.main:app --reload
```

A branch that adds a migration applies it to the database it opens. `main` then
refuses to start on that database, because it records a migration `main` does
not have. Give such a branch its own data directory (`DATA_DIR`, or
`SHELF_DATA` for `make dev`), or copy the directory first and restore the copy
before you go back to `main`.

`SHELF_DISABLE_RATE_LIMIT=1` is handy while iterating on login or `/api/`.

## Tests and lints

| Command | What |
|---|---|
| `make test` | Unit + integration, quiet and parallel (~1500 tests, excludes `tests/e2e/`) |
| `make test-fast` | Re-run only the last failures |
| `make test-verbose` | Per-test output |
| `make test-cov` | Unit suite with line coverage of `app/`, missing lines per file (reports only; not on any gate) |
| `make test-e2e` | Playwright E2E, serial; starts its own server. `E2E_SHARD=2/6` runs the second of six slices, as CI does |
| `make test-e2e-par` | The same suite on 8 workers, each with its own server |
| `make test-e2e-firefox` | The browser tests marked `firefox`, serially, in Firefox. See [Firefox](#firefox) |
| `make test-sqlite` | The query-plan tests on SQLite 3.45.1, the version on GitHub's runners. Run it before you push a change to SQL, an index or a query-plan test. The first run downloads and builds that version, so it needs `gcc` and the network |
| `make test-contract` | Live UPC Item DB contract check — spends one trial lookup; run at release, never on a gate |
| `python -m pytest tests/test_items.py::test_x -v` | One unit test |
| `python -m pytest tests/e2e/test_scan.py -v -m e2e` | One E2E file |
| `make checks-fast` | Offline lints: secrets, leftover merge conflict markers, CSRF, base-path URLs, colours that ignore the light and dark theme, the household-scoped `*_live` read and write seams, Alpine CSP, service-worker version, test conventions, Python lint (ruff: unused imports and variables, redefinitions, syntax errors), README test-count badges, workflow action pins and time limits, the size of the Docker Hub text |
| `make badges` | Restamp README's two test-count badges from `pytest --co` — CI runs this on the push to `main` (the `restamp` job below); run it locally to see your work, but **never commit the result in a pull request**. Refuses a suite that lost more than 5% of its tests; `make badges SHRINK=1` accepts such a fall once ([below](#readme-test-count-badges)) |
| `make checks` | All checks incl. `check-lock`, `check-lock-selftest`, `pip-audit`, licenses, `check-base-image` and `check-actions` (network) |
| `make lock` | Regenerate the hashed `requirements*.txt` locks from the `.in` files |
| `make lock-upgrade` | The same, taking new versions of indirect dependencies |
| `make check-lock` | Fail if a lock (versions or hashes) is not what `make lock` produces (network) |
| `make check-lock-selftest` | Prove `check-lock` fails on an invented hash (network) |
| `make pin-base` | Rewrite the Dockerfile's `python:3.12-slim` digest pin to the tag's current multi-arch digest (needs Docker Hub) |
| `make check-base-image` | Fail if the Dockerfile's base-image digest is not the tag's current one; fix with `make pin-base` (needs Docker Hub) |
| `make check-workflows` | Fail if a workflow action is not pinned by commit SHA with its exact version in a comment, if a job sets its own Python or Node version, if either is written where the lint cannot read it (inside `{...}`, or with its value on the next line), or if a job has no time limit (offline; part of `checks-fast`) |
| `make check-actions` | Fail unless every pinned action's SHA is the commit its version tag points at; a lookup that fails is a failure, not a pass (needs GitHub) |
| `make check-dockerhub` | Fail if `DOCKERHUB_README.md` is over 24,900 bytes: the publish step cuts the Docker Hub page text at 25,000 bytes and reports nothing (offline; part of `checks-fast`) |
| `make css` | Rebuild `static/css/app.css` and restamp `SW_VERSION` — run it after any template/JS change to see your work, **but leave the output out of a pull request** |
| `make i18n` | Extract every marked string into each `.po` and compile the `.mo` files. It also fills each empty book-language name from CLDR; a translator's value is never replaced. Commit the `.po`; a pull request leaves the `.mo` out (CI's `restamp` job compiles it on `main`) |
| `make check-conflicts` | Fail if a line of a tracked text file begins with a git conflict marker (part of `checks-fast`) |
| `make check-colours` | Fail if a template, a script or text sent from Python has a colour that ignores the light and dark theme ([which to write](#rules-that-bite)) (part of `checks-fast`) |
| `make check-i18n` | Fail if a `.po` misses a marked string, a `.mo` is stale (only reported on a pull request), a template string has a bare `%`, or text a reader sees is not marked for translation (part of `checks-fast`) |

Unit and E2E tests **cannot share one pytest invocation** — always use the
targets above. If either suite loses more than 5% of its tests, `make badges`
and `make check-badges` refuse, also on a pull request
([README test-count badges](#readme-test-count-badges)). `make verify` runs both
suites and counts nothing itself.

`make qa` runs every test and check, then writes three review reports with a
Claude agent (code, security and test coverage; `make reports` writes only
those). They land in `reports/`, which is gitignored. `MODEL=` picks the model.
`make fix` opens an interactive session that works through them, and
`make install-hooks` adds a pre-push hook that runs `make test-all`.

`make check-ruff` runs ruff with the rule set in `ruff.toml`, and
`python -m ruff check --fix app tests scripts` repairs most findings.

**CI has six jobs** in `test.yml`; `test` runs as two and `e2e` as six. Three of
the six behave differently on a pull request than on a push to `main`:

| Job | What it does |
|---|---|
| `restamp` | Push to `main` only. Rebuilds with `make css` and `make badges`, recompiles the UI catalogs with `python scripts/i18n.py compile` (compile only, never extraction), then commits **only the generated paths that actually changed** — any of `README.md`, `static/css/app.css`, `static/sw.js`, `app/locales/*/LC_MESSAGES/*.mo`, and never one already current — as `github-actions[bot]` (`Restamp generated output after merge`) and pushes to `main`. `test`, `lint`, `css` and `e2e` below check out whatever this job produced (or the pushed commit unchanged, on a pull request or when nothing needed restamping) rather than the raw push |
| `test` | Two parallel jobs, each half of the unit and integration tests: `make test TEST_SHARD=1/2` and `2/2` |
| `lint` | `make check-lock`, `make check-lock-selftest` and `make checks-fast` |
| `e2e` | Six parallel jobs, each `make css`, then one sixth of the suite: `make test-e2e E2E_SHARD=1/6` to `6/6`. A slice is a run of whole files in order. The suite is always judged against a stylesheet rebuilt from the templates in that checkout |
| `css` | Rebuilds with `make css`. The **rebuild** runs on every event, so a template or `static/css/input.css` change (it holds the `@theme` colours and the `@source` paths) that breaks compilation still fails cheaply. The **comparison** against the committed output fails on push to `main` and is advisory (a `::notice::`) on a pull request |
| `generated-output` | Pull requests only. Fails if the merge result changes `static/css/app.css`, `sw.js`'s `SW_VERSION`, either README badge count, or adds, changes or deletes any `app/locales/**/*.mo`, relative to the base branch |

**Every job in every workflow has a time limit**, `timeout-minutes`, so a hung
test does not hold a run for GitHub's six hours. Each slice of `test` has
50 minutes, each slice of `e2e` 60. When one regularly needs more than 45, add a slice:
change the `shard:` list and the number after the `/` together.

**A browser test that runs for five minutes names itself.** The log then shows
`STILL RUNNING after 300 s:` with the test, its phase (setup, call or teardown),
the line where it waits and the address of each page it has open. The notice
changes nothing: a slow healthy test may print it and still pass. If the job is
cancelled later, that line names the test that hung
(`tests/e2e/still_running.py`).

**The whole browser suite runs serially once a night**, on `main`, in
`nightly-e2e.yml`. All its files share one server there, so it is the only run
that finds a test that breaks on rows left by a file in another slice. A slice
on a push or a pull request finds such a clash only between its own files, and
`make test-e2e-par` only between the files one worker happened to run. A red
night opens an issue, **Nightly serial E2E run is failing**, or comments on it
if it is already open. It never blocks a
release, so a clash between slices may be found after a tag. Such a fault is
usually in a test, not in Shelf.
A second job of that workflow runs a small set of tests in
[Firefox](#firefox). The issue closes on a night that is green in both.

**Every action in every workflow is pinned by commit SHA**, with its exact
release (`vX.Y.Z`) in a comment beside it, because a tag can be moved to
different code. The `restamp` and publish jobs hold write tokens, and the nightly
run's `report` job and the language-request check can write issues. Python and
Node are set once in each workflow that uses them, `test.yml` and
`nightly-e2e.yml`, in its top-level `env:`. Python is held equal to the
Dockerfile's `FROM python:X.Y`. `make check-workflows` enforces the pins,
those two rules and the time limits, and `tests/test_nightly_workflow.py` holds the two workflows
equal. To upgrade an action, change the SHA and the version comment together,
then run `make check-actions`, which asks GitHub what the tag points at.

The split exists because **a pull request carries no generated output** — see
[CONTRIBUTING.md](../CONTRIBUTING.md). Those artefacts are regenerated on
`main` by CI — the `restamp` job above, triggered automatically by the push
that merges the pull request, with no human step in between — so on a pull
request the staleness checks cannot be satisfied and report instead of
failing (`make check-i18n` likewise only reports a stale `.mo` there, while a
`.po` missing a marked string still fails); the `generated-output` job is what
keeps the files out of the diff in
the first place. A parse failure is never downgraded: a check whose parser has
stopped matching is a disarmed tripwire, not staleness, and it fails
everywhere.

`generated-output` compares the merge result against the base it merges into,
not against the commit the branch was cut from — so a branch that is merely
behind `main` is not blamed for a restamp `main` made since, while a merge that
resolved a generated value to the branch's stale side is still caught.

Run `make test`, `make test-e2e` and `make checks-fast` locally before pushing,
and `make test-sqlite` too if you changed SQL, an index or a query-plan test.

An E2E run may end with an **E2E environment retries** section. Each line
means Chromium lost one of a page's own `/static/` files to
`net::ERR_NETWORK_CHANGED`, which is a change in the host's network, not
something the app did. The harness then re-loaded that page once. Nothing else
is ever retried: no form post, no `fetch`, no test. A load that sent a write
is not redone. A failed test's output
also carries an **e2e page record** section for each page it opened, listing
failed requests, non-2xx responses, console errors and the writes it sent. A
record that starts with `ENVIRONMENT FAULT` points at the environment, not at
the code.

A browser test can pass and still show an **ERROR at teardown** that says
`a test server asked for outside hosts`. The server that the test used tried to
reach another site. The call was refused, and the message names the hosts. A call
that a server finishes late can be charged to the next test in the same worker,
so run the named file alone first. Then choose one:

- Answer the browser's request with `page.route`, when the test is about the page
  and not the lookup.
- Add an answer to the stub (`_UpcStubHandler` in `tests/e2e/conftest.py`), when
  the server's own handling of the reply matters.
- Mark the test `@pytest.mark.refuses("host", ...)`, when asking and being refused
  is the point. The hosts must match exactly: a message that ends in
  `but never asked` means that a name is out of date.

**Unit tests are offline.** In `make test` a call to any address but this machine is
refused before it leaves, the lookup of the name too (`tests/offline.py`). The app
often goes on without an answer, so the test can pass and still show an **ERROR at
teardown** that says `asked for outside hosts`, with the test and the hosts. Give the
test a stand-in: replace the client function of the service, or answer its address
with `respx`. Look first whether `tests/conftest.py` has one, such as `no_cover_art`.
A test that means to be refused wraps the call in `with offline.refused():`. A server
on `127.0.0.1` and a replaced transport work as always. Child processes are not watched.

CI does **not** run `make test-contract`, and neither does any gate target.
The release gate makes no live third-party call — that is a stated invariant
(`architecture.md`, Testing), and the contract test is the deliberate exception
that lives outside it.

### Firefox

**A small set of browser tests also runs in Firefox.** Every other run uses
Chromium. The nightly workflow, `nightly-e2e.yml`, has a second job, `firefox`, that runs
`make test-e2e-firefox`: the tests marked `@pytest.mark.firefox`. Both jobs report
to the one issue, which names each engine's result and closes on a night that is
green in both. A test that is red in Firefox only may be a fault in Shelf.

- To run it here, install the browser once: `python -m playwright install firefox`.
- `E2E_BROWSER=firefox` chooses the engine for any browser test, marked or not:
  `E2E_BROWSER=firefox python -m pytest tests/e2e/test_browse.py -q -m e2e`.
  Not set, it is Chromium. Any other name stops the run.
- Mark a test when it covers something people do every day, or when it would have
  caught a fault that only Firefox has. Keep the whole set under ten minutes on
  GitHub.
- A test that starts Chromium by itself or uses a Chromium-only feature cannot be
  marked: one that uses `is_mobile`, the clipboard permission, or the browser's
  `online` event after `set_offline(False)`, and the ones in `test_copy_buttons.py`.
- Safari's engine, WebKit, is not run anywhere.

### Service worker versioning

`static/sw.js` precaches the store-mode shell **cache-first**, keyed by a cache
name built from `SW_VERSION`. If a precached file's bytes change and the version
does not, returning browsers keep serving the stale copy — neither
`Cache-Control` nor a hard refresh dislodges it, and unit tests, Playwright and
`curl` all bypass Cache Storage entirely.

So `SW_VERSION` is **generated, not written**: it is `v` plus the first 8 hex
chars of a sha256 over the sorted `PRECACHE` paths and their contents.
`make css` stamps it (`scripts/stamp_sw_version.py`); `make check-sw-version`
and `tests/test_store.py` fail if the committed value is stale or hand-edited.
`static/css/app.css` is precached, so a Tailwind rebuild renames the cache by
itself. On `main` the two are committed together by CI's `restamp` job; **in a
pull request neither travels at all** — the stamp is one token, so a restamp
in each PR collides across a batch. On a `pull_request` build
`check-sw-version` and its pin in `tests/test_store.py` report the drift and
pass, and the `generated-output` job refuses a PR that changed the value. A
parse failure still fails everywhere: that is a disarmed tripwire, not
staleness.

Two rules survive automation:

- **Never add `sw.js` to its own `PRECACHE`** — stamping would change the bytes
  the stamp is derived from and never converge. `test_stamp_is_idempotent`
  guards it.
- **Only `store.html` loads a precached stylesheet or script from `/static/…`.**
  Every other template uses `/static/live/…`, which serves the same file. Right
  after an upgrade the old release's worker is still in control, and it answers
  the `/static/…` address with the old file. So when you add a file under
  `static/css/` or `static/js/` to `PRECACHE`, move its links in the other
  templates, and never put a `/static/live/` path in `PRECACHE`.
  `TestPrecachedFilesOutsideStore` in `tests/test_store.py` guards both, and
  `tests/e2e/test_upgrade_first_load.py` plays an upgrade in a browser.

### README test-count badges

README's **unit tests** and **e2e tests** badges quote how many tests each
suite carries. Both are **generated, not written**: `scripts/stamp_test_badges.py`
takes the numbers from `pytest --co` — collection only, so it is offline and
takes seconds — and rewrites the shields.io URLs in place.
`make badges` stamps them, `make check-badges` (inside `make checks-fast`, so
CI runs it) fails if the committed numbers no longer match what collects —
except on a **pull-request build**, where it reports the drift and passes.
Every PR that adds a test would otherwise go red on the badge alone, and a PR
that restamps it collides with every other restamping PR on one README line.
CI's `restamp` job restamps the badge on the push to `main` instead, and the
`generated-output` job refuses a PR that restamped it anyway — which is what
the advisory alone did not prevent.

**The badge is also the floor.** When either suite collects more than 5% fewer
tests than its badge says, `make badges` and `make check-badges` both refuse and
write nothing. Without that, a lost folder of tests would be restamped into a
smaller number and nobody would notice. Each restamp moves the floor, so there
is no second number to keep.

- **It holds on a pull request too.** An old badge is only reported there; a
  fall of more than 5% fails.
- **A fall on purpose** is accepted once with `make badges SHRINK=1`, and the
  smaller badge is the new floor. A pull request cannot carry the badge, so one
  that removes that many tests stays red until the owner takes it in that way.
- **On `main`** a refused restamp fails the `restamp` job, and `test`, `css` and
  `e2e`, which wait for it, do not run.
- **A smaller loss is not refused.** Losing one test file is usually under 5%
  and shows only as a lower number.
- **A collection that fails is refused** in every case, `SHRINK=1` included:
  pytest prints a count even when it could not read a file.

The counts come from collection rather than from a run on purpose. Collection
cannot pass or fail, so the badge asserts only *"this suite contains N tests"*,
which is a fact about the tree; whether they pass is what the **CI** badge
beside them already says. A badge that re-stated the pass/fail state would be a
second copy of it, free to disagree.

Add a test and forget to restamp and `make checks-fast` fails locally with the
two numbers side by side — the same bargain as `SW_VERSION`. A push to `main`
normally does not go red over it: the `restamp` job restamps the badge before
`test` runs, so `main`'s own gate sees a tree that already matches. The
exception is a run the tip has outrun — if a second merge lands while the first
run is still going, the first run makes no commit and its `test` job judges the
un-restamped tree, badge failure and all. That run goes red and the newer one,
whose tree carries both merges, restamps and goes green. On a pull request it is
the opposite bargain: restamping is what fails, and the drift is reported
instead, up to the 5% floor.

### Responsive geometry

`tests/e2e/test_responsive.py` measures every top-level page at
320/390/430/640/768/1024px and fails on two things a class-string lint cannot
see: a page that scrolls sideways, and a text control squeezed below 80px of
content box. 640, 768 and 1024 are the `sm:`, `md:` and `lg:` breakpoints — a
breakpoint's own width is the worst case for the layout it turns on, since the
wide row has just started rendering and has the least room it will ever have. **Add the
breakpoint width here whenever you introduce a new stacking seam.** A control
that is narrow by design opts out with `data-narrow-ok`, so exemptions stay
greppable.

Tests are isolated: an autouse fixture gives every test its own temp data
dir; use the `client` / `admin_client` / `editor_client` / `viewer_client`
fixtures (CSRF pre-seeded, rate limiting off) and `db` for direct SQL. See
`tests/conftest.py`.

E2E tests fail on a **dirty browser**: every Playwright page is watched for
uncaught errors, and a test that leaves one behind fails at teardown even when
its own assertions passed. The failure quotes Alpine's expression text, which
usually names the culprit outright — and, when there is something to say, the
failed requests, non-2xx `.js` responses and component-registration state that
explain *why* the page broke. On a healthy page that block is absent and the
message is unchanged.

There is still no general opt-out, but there is now **one sanctioned
suppression contract**. `tests/e2e/test_component_load_guard.py` defines it,
and `tests/e2e/test_env_fault_retry.py` is its second user. It applies to a test whose *subject is the
error* — one that deliberately breaks a script load to prove the app reports
it. The sequence is fixed: build the page inline with
`attach_page_guard(ctx.new_page())`, assert the expected error signature
yourself, clear the recorder lists on the Page, then call `assert_page_clean`
before the context closes. Clearing is not evasion — the errors are what the
test just asserted, and the trailing check still proves nothing *unexpected*
rode along. Any other test that wants to provoke an error needs its own
contract designed first; do not copy this one to silence an inconvenient
failure. The harness also discards a page's records once, when it re-loads a
page after an environment fault. That is not a suppression: the load is done
again, and recorded in full.

**Never wait with `wait_for_load_state("networkidle")` after a click.** It does
not wait for what you mean: Playwright resolves it immediately when the page has
already reached the state, and right after a click it usually has, because the
request the click starts may not have been issued yet. So the wait returns at
once and the assertion races whatever the click began. Arm the waiter **before**
the click, and pick it by **what the following assertion reads** — not by what
the click fires:

| the assertion reads | the waiter |
|---|---|
| nothing in flight (the click makes no request) | delete the wait; `expect(...)` auto-retries |
| the new document | `with page.expect_navigation(): click()` |
| the response, or the DB behind it | `with page.expect_response(<predicate>): click()` |
| a swapped HTMX fragment | `with page.expect_response(lambda r: "/api/search" in r.url): click()` |

`make check-tests` enforces this with an allowance of zero. `wait_for_load_state`
after a `goto()` is the documented use and stays legal — only the adjacency to a
click or a press is not. **G83** in `GOTCHAS.md` carries the reasoning, including
why `wait_for_url` is not the fix for a handler that redirects back to the URL
it posted from.

**Import only declared packages in a test.** `make check-tests` refuses an import
that is not in `requirements-dev.txt`: with a package only your machine has, the
suite passes there, and on GitHub not one test starts.

**Never assert something that is true on every page.** `make check-tests` also
refuses three assertions in `tests/e2e/`, alone or inside an `or`: `assert True`,
that `body` is visible, and that the text of `body` is not empty. An error page
passes all three. Assert on the heading, row or control the test is named for.

## Rules that bite

- **Strict CSP.** No inline `<script>`, no `eval`, no CDNs. All JS/CSS lives
  vendored in `static/`.
- **Alpine CSP build.** Expressions must be simple; nested or bracketed
  `x-model` bindings silently drop input, and an assignment to a property
  (`$el.form.x.checked = true`) does nothing. Guard a *chain* with a ternary, never
  `&&` — the CSP build evaluates both operands before applying the operator, so
  `x && x.prop.length` throws when `x` is `false` or `null` (`x ? x.prop.length
  : ''` is safe, and optional chaining doesn't parse at all). `make
  check-alpine` enforces all three, though it only sees the statically obvious guard
  shapes — a plain identifier dereferenced two levels deep or called as a
  method.
- **The script load order in `<head>` is load-bearing**, and `make
  check-alpine` enforces it too. A script under `static/js/` that calls
  `Alpine.data()` is a **classic** script — never `defer`, never `async`;
  `component-load-guard.js` comes **first**, ahead of every registering script;
  and Alpine's own tag is the only deferred one and comes **last**. Disturb any
  of the three and the affected page throws `Undefined variable` once per
  binding, with the guard installed too late to say which file was lost.
  A new `Alpine.data('name', …)` also needs a `name: 'file.js'` entry in the
  guard's `SCRIPTS` map, or losing that file goes unreported — the same lint
  fails until it is there.
- **Never emit a root-relative URL.** Shelf can run under a URL sub-path
  (`SHELF_BASE_PATH`). Templates write `{{ base_path }}/browse`, never
  `href="/browse"`; scripts write `fetch(shelfUrl('/api/x'))`, never
  `fetch('/api/x')`. A path variable from the server is prefixed in the
  template: `{{ base_path }}{{ load_more_url }}`, and a URL passed into a
  translated string is `base_path ~ '/settings'`. HTML built in Python uses
  `f'{app_config.BASE_PATH}/settings'`. Redirects need nothing — a stage
  prefixes their headers. `make check-base-path` reads templates, scripts
  and `app/**/*.py` and enforces it; a
  deliberate exception carries `base-path: ok — <reason>` on the same line.
- **A message must reach a screen reader.** `showToast` does it for you. A message
  that Alpine or a script fills or shows gets `data-announce="error"` or
  `data-announce="status"` on the element with the text. A message in HTML from the
  server gets `role="alert"`. Never give one element both, and do not mark a message
  that also raises a toast: it would be said twice. `tests/test_announce.py` fails on
  red text shown by Alpine without a mark, and on a second way into the toast
  container. A save that opens another
  page leaves its message for that page with `next_page.say` (`app/next_page.py`); a
  toast on the page that goes is never heard. The rest of
  the rule is in [architecture.md](architecture.md), *Frontend*.
- **Name the theme's colours, never a fixed one.** Shelf has a light and a dark
  theme, and you see only the one your device has. Use the `shelf-*` classes, and
  `var(--shelf-…)` in a style or an SVG. The values stand in one list in
  `static/css/input.css`. `make check-colours` enforces the rest:
  - emphasis on a neutral surface is `text-shelf-strong`. `text-white` is only
    for a solid coloured fill, with both in the same class list
    (`bg-shelf-accent text-white`). The error fill is light in the dark theme, so its
    text is `text-shelf-bg`;
  - do not fade text (`text-shelf-muted/70`) and give a placeholder no colour.
    `text-shelf-muted` is the faintest text that can be read in both themes;
  - `dark` on an element gives that part of a page the dark colours, for text over
    the camera or the yellow Wishlist badge;
  - a page with its own `<html>` takes the theme class from the server, as
    `base.html` does.

  Browser tests get a dark device. A test of the light theme asks for it, with
  `color_scheme="light"` or `page.emulate_media`.
- **Mark every text a reader sees.** `{{ _('...') }}` in templates,
  `t('...')` in scripts, `i18n.gettext(...)` in Python, with one string for a
  whole sentence and named places for its values. `make check-i18n` refuses,
  on a pull request too:
  - a sentence in the first argument of `showToast`, `setStatus`, `alert`,
    `confirm` or `prompt`, outside `t()`, also inside a `${...}`;
  - any word in `hx-confirm` or `data-confirm`, and two plain words in a row in
    page text, `placeholder`, `title`, `aria-label` or `alt`, outside `_()`. The
    two words may stand on different lines, but Jinja between them keeps them
    apart;
  - a literal that a printed `{{ ... }}` can show, in page text or in one of
    those attributes (one word is enough), and two plain words in a row handed to
    a macro, in `{{ f(...) }}` or `{% call f(...) %}`, outside `_()`;
  - a media type printed as its code or its English name, also from a loop over
    `media_types.items()` or `.values()`. Write
    `_(media_types[x]) if x in media_types else x`;
  - in Python, two plain words in a row, or one word beside a value (in an
    f-string or before `%`), that reach a reader outside `gettext`, `ngettext`, `pgettext` and
    `N_`: the first argument of `_toast_header`, `HTMLResponse`, `_refusal`,
    `_refuse`, `refuse`, `_not_found`, `_assist_message` or `_bulk_refusal`; the
    `detail` of an `HTTPException`; a dict value under `message`, `error`,
    `notice`, `note`, `reason` or `search_note`; the text of a raised error that a
    page shows (`ItemValueError`, `KomgaError` and the others in
    `_SHOWN_ERRORS`, with their subclasses). It follows `a if b else c`, `or`, `+`
    and a variable. `api_v1.py` is left out: the API answers in English.

  It misses a single word in page text or handed to a macro, a call through an
  attribute in a script (`ns.f(...)`), a value handed to `_()` and words in
  `{% set %}`. In Python it misses a text in a tuple or handed to any other
  function, one built with `+=` or joined with `+` from single words, and a dict
  of texts read by name. Check those yourself. A line that is
  right as it is carries `i18n: ok — <reason>` in a comment on the same line; for
  two words on different lines, any line from the first to the second will do, and
  for a Python string any of its lines. A
  marker with no reason is refused.
- **Raw `fetch()` must send `X-CSRF-Token`, and an event stream is opened with
  `shelfStream(shelfUrl('/…'))`**, never `new EventSource(…)`: it names the person
  and library the page was drawn for, so the server can refuse a stream from an old
  page. `make check-csrf` enforces both; HTMX is configured globally in `base.html`.
- **`MIGRATIONS` in `app/database.py` is append-only.** Never edit or
  reorder an existing entry; migrations must be replay-safe. An entry is
  one SQL statement or one Python step; a table rebuild (changing a unique
  key) is a Python step through the rebuild helper (`KeySpec` and
  `_rebuild_key`), never a hand-written `CREATE TABLE`.
- **Browse filters are declared once**, in `app/browse_filters.py`. Add a
  `BrowseFilter(...)` there rather than editing `hx-include` lists, SQL
  conditions or `browse.js` by hand — they all derive from it.
- **Items are created through one function**, `insert_item()` in
  `app/services/item_write.py`. Call it inside an existing `with get_db()`
  block. Adding a column to `items` no longer means auditing a dozen insert
  sites.
- **Every tenant table is read through a household-scoped view** — `items_live`,
  `copies_live`, `locations_live`, `tags_live` and the rest, all created per
  connection by `get_db()` and filtered on the connection's household
  (`docs/architecture.md`, *Households*). An `INSERT` into a table that carries
  `household_id` names it, and an `UPDATE` or `DELETE` on one carries
  `AND household_id = (SELECT household_id FROM temp._scope)`; `make
  check-deleted` enforces all three. Items and copies, in particular: `items_live`
  filters `deleted_at IS NULL`; `copies_live` joins the items relation, so a
  copy is live only if it and its item are untrashed and the copy has not left
  the household (`left_on IS NULL`). Write `FROM items_live` /
  `JOIN copies_live`, never the bare tables; `make check-deleted` enforces both
  and matches `JOIN` as well as `FROM`, because several files reach a table
  through a join alone. Writes stay on the physical tables, as do the reads
  that exist to predict a UNIQUE violation and the few that must *find* a row
  the view hides — each allowlist entry states which (`GOTCHAS.md` G107).
- **A route that decides on a `SELECT` guards and writes in one
  transaction.** `db.execute("BEGIN IMMEDIATE")` goes first in the block,
  above the guard query — a bare `SELECT` opens no transaction, so guarding in
  one block and inserting in another takes the write lock only at the INSERT
  and a rival can commit in the window (`GOTCHAS.md` G18). Nothing that opens
  a second connection or writes a log record may run inside that block; carry
  the outcome out (`existing`, `item_id`, `value_error`) and act on it after
  the block closes (G3). A pre-check placed *before* an outbound lookup is
  allowed to read unlocked, because it only saves a paced request — it must
  decide nothing.
- **Item routes live in five modules** — `items.py` (scan, CRUD, search,
  bulk ops), `items_covers.py`, `items_covers_bulk.py`, `items_csv.py` and
  `items_catalog.py` —
  sharing helpers from `items_common.py`. Import that as a *module* and call
  through it; a from-import binds a copy that tests cannot patch. Settings is
  likewise one template per tab under `templates/fragments/settings/`.
- **`from app.config import X` freezes the value at import time.** Read
  `app.config.X` at call time instead; tests override config.
- **Tailwind output and the compiled catalogs are committed — but regenerated
  by CI's `restamp` job on `main`, not in a pull request.** The committed
  `static/css/app.css` is the only stylesheet the image ever serves, and the
  committed `.mo` files are the only translations it serves (the image has no
  Babel). So a tag placed on a commit before its restamp ships a page with
  missing styles and an unstamped `SW_VERSION`, or with translations merged
  into a `.po` but still English on screen. `restamp` is what keeps `main` current, but it commits *after*
  the push it reacts to — so the thing to check before tagging a release is
  that `main`'s tip is still the commit you meant to tag. A pull request
  nonetheless leaves the output out: see the `generated-output` job above.
  The build is Tailwind CSS 4's `@tailwindcss/cli`, pinned exactly in
  `package.json`; the theme and the scanned paths live in
  `static/css/input.css` (`@theme`, `@source`) rather than in a JavaScript
  config file. The output uses cascade layers, `color-mix()` and
  `@property`, so it needs **Safari 16.4, Chrome 111 or Firefox 128**. Older
  browsers lose colours with an opacity modifier and the `@property`-backed
  utilities — store mode on an old phone is the case to watch.
- Before touching migrations, Alpine components, covers, the service worker
  or outbound rate limiting, read the matching entry in `GOTCHAS.md`.

## Project layout

```
app/
  main.py          FastAPI app, middleware (CSP, rate limit, auth, CSRF), lifespan tasks
  body_limit.py    request-body ceilings, enforced before any middleware reads a body
  nav.py           nav tab registry, groups, and auto-hide
  browse_filters.py  the Browse filter set — SQL, querystring and UI, declared once
  config.py        paths, media types, platforms, vision caps, per-host rate limits
  database.py      SCHEMA + append-only MIGRATIONS
  auth.py, crypto.py
  routers/         one per feature: items (scan/CRUD/search), intake, store, series,
                   share, tags, valuation, sync (ABS), hardcover, checkouts, locations,
                   platforms, archive, settings, auth_routes, pages
  services/        external clients + domain logic: openlibrary, hardcover, googlebooks,
                   dnb/sbn/national + bib_normalize, igdb, tmdb, isbndb, upc, covers +
                   cover_queue + cover_fill, vision + tiling, audiobookshelf, archive,
                   reading_imports, notify, outbound
  templates/       Jinja2 pages + fragments/ for HTMX swaps
static/            vendored JS/CSS, Alpine components, service worker, Tailwind output
tests/             unit/integration; tests/e2e/ Playwright
scripts/           lint scripts (CSRF, Alpine CSP, test conventions), intake eval
Makefile, Dockerfile, entrypoint.sh, docker-compose.yml (dev defaults)
```

See [Architecture](architecture.md) for how the pieces fit.

## Submitting changes

Read [CONTRIBUTING.md](../CONTRIBUTING.md). Short form: open an issue first
for anything non-trivial, run `make test`, `make test-e2e` and
`make checks-fast check-lock check-lock-selftest check-deps check-licenses`
(and `make test-sqlite` if you changed SQL, an index or a query-plan test),
and fill in the PR template. Run `make css` to see a template change rendered,
but keep the generated output — `app.css`, `SW_VERSION`, the README badges,
the `.mo` catalogs — out of the pull request.

## Releases

Releases are tagged `vX.Y.Z`; pushing the tag triggers the Docker Hub publish
workflow (`.github/workflows/docker-publish.yml`). `CHANGELOG.md` is the
release artifact — there is no version string in code.

**How a copy knows its version.** The image carries `CHANGELOG.md`, and
`app/version.py` takes the version from its first `## [X.Y.Z] - date` heading.
That heading is the same in an image built from `main` after the release, so the
version alone does not make a build a release. The publish workflow passes the
tag as the build argument `SHELF_RELEASE`, and the Dockerfile writes it to
`/app/RELEASE`. Only when that file holds `v` and the changelog's version is the
build a release. Every other build is "built from source". `python -m app.version`
prints the answer: `X.Y.Z`, or `X.Y.Z+source`.

**What the workflow checks before it pushes.** `scripts/check_image.sh` runs on
the image built for the secret scan. The image must name the version of the tag,
and, started with its normal command and an empty data volume, turn healthy
within two minutes. If not, nothing is published. It checks the AMD64 image only;
the ARM64 image is built and pushed without being started. By hand:

```bash
docker build -t shelf:check .
scripts/check_image.sh shelf:check            # expects a source build
scripts/check_image.sh IMAGE vX.Y.Z           # expects that release
```

A tag must be exactly `vX.Y.Z` and match the changelog's first release heading.
Any other tag publishes nothing, and that includes a pre-release tag such as
`vX.Y.Z-beta.1`. A release tag also moves `latest`. The workflow can be started by
hand too, to publish a source build for a test. It then asks for an image tag, and
leaves `latest` alone unless you type `latest` as that tag.

## Weblate (maintainers)

Community translations come in through Hosted Weblate (libre plan) as pull
requests. Weblate never pushes to `main`: the public repository's tree is
replaced from the maintainer's source at every release, so a translation that
reached `main` without going through a merged pull request would be deleted by
the next release. The settings below keep Weblate and this repository from
rewriting each other's lines.

**Project and components.** One project, two components, both
*gettext PO file* with **no template for new translations**:

| Component | File mask |
|---|---|
| `messages` | `app/locales/*/LC_MESSAGES/messages.po` |
| `js` | `app/locales/*/LC_MESSAGES/js.po` — repository `weblate://<project>/messages`, so both share one checkout |

Simplified Chinese lives in `zh_Hans/`. Weblate has a `zh_Hans` language;
confirm at connect time that the mask maps the directory to it without a
language alias.

**Version control.** *GitHub*, connected through the Hosted Weblate GitHub
App (no collaborator invite, no hand-made webhook). Leave **Push branch
empty**, so Weblate opens pull requests instead of pushing. Merge style:
**rebase**.

**File format parameters.** Set `po_line_wrap` to **`65535`** (no wrapping,
but still a line break after each `\n`), to match `scripts/i18n.py`, which
writes with Babel at `width=0`. With Weblate's default of 77, every long string
a translator edits comes back wrapped, the next `make i18n` unwraps it, and
Weblate's following rebase conflicts. Not `-1` either: that also stops breaking
at `\n`, so a string containing a newline comes back on one line and is split
again by the next `make i18n` (measured with translate-toolkit 3.21, the
library Weblate saves PO files with).

**Add-ons — leave these off:**

- *Squash Git commits* — Weblate's rebase can no longer recognise its own
  commits after a squash, and the component locks.
- *Generate MO files* — `.mo` files are generated output here, compiled by
  CI's `restamp` job with Babel. A pull request carrying them is refused by
  the `generated-output` check.
- *Update PO files to match POT* — there is no `.pot`. `make i18n` extracts
  fresh and merges into every `.po`.

**Book-language names arrive filled.** `make i18n` fills each empty
book-language name (`BOOK_LANGS` in `app/services/national.py`) from Babel's
CLDR data, with its first letter capitalised. It never replaces a non-empty
`msgstr`, so a translator's value always wins, and it adds no fuzzy flag.

**Licence and checks.** Translation licence AGPL-3.0, the same as the code.
Make the *Python format* check an **enforced check**, so a broken
`%(name)s` shows in Weblate's editor rather than as a red `check-i18n` later.

**Adding a language** stays a repository change (`SUPPORTED` and
`LANGUAGE_NAMES` in `app/i18n.py`, `LANGUAGES` in `scripts/i18n.py`, then
`make i18n`). A catalog Weblate created on its own would never be served.
To open a language for translators before users see it, add it to `LANGUAGES`
only and run `make i18n`; add it to `SUPPORTED` and `LANGUAGE_NAMES` once enough
is translated.

**Merging a Weblate pull request: merge commit, never squash**
(`gh pr merge --merge`). Weblate's documentation is explicit that squash
merging breaks its rebase. A merge commit also keeps each translator as the
author of their own commits in the public history. Human pull requests are
still squash-merged.

**Language requests become issues.** `.github/workflows/language-requests.yml`
runs `scripts/language_requests.py` once a day. It opens a "Language request"
issue for each language asked for on Weblate that has no catalog and no issue
yet. Closing the issue declines the language for good. Once the language is
listed on Weblate, the same run mentions its requesters in a comment on its
first string, which Weblate sends them as a notification. That needs the
`WEBLATE_TOKEN` repository secret: a Weblate project token (Shelf Library →
API access) in a team whose only role is Translate. A welcome due with no token
fails the run. A language is welcomed once; the script finds its earlier
comment in Weblate's history.

**Translators are credited in `TRANSLATORS.md`**, linked from the README.
`make translators` writes it from git history: a commit counts for a language
when it adds translated text that its parent had in no catalog, so new
untranslated strings, a reworded source string or a renamed catalog credit no
one. It needs the whole public history, so run it at release time against a
full clone of `dgahagan/shelf` (`make translators HISTORY=<clone>`); a shallow
clone is refused.
