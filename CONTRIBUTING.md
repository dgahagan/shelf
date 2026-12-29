# Contributing to Shelf

Thanks for your interest! Shelf is a personal project that I'm happy to share.
Here's what that means in practice:

- **Bug reports are very welcome.** Please use the issue templates and include
  your version, browser, and any relevant logs (Settings → Logs, or
  `docker compose logs shelf`).
- **Feature requests are welcome** — no promises. The
  [roadmap](docs/roadmap.md) follows what my own library needs first, but user
  reports regularly shape it, and requests that fit get folded into a group
  there. It carries no dates and no ordering on purpose.
- **Pull requests are considered**, and every open PR now gets a decision at
  each release — merged, or a comment saying what it is waiting on, or a
  comment saying why it is closed. That is a decision, not a review queue: it
  may still be "not yet". For anything bigger than a small fix, open an issue
  first so we can talk about the approach before you invest time.
- **Docs fixes are always welcome** — the user guide lives in
  [`docs/`](docs/README.md); a typo PR needs no issue.

Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Development setup

```bash
git clone https://github.com/dgahagan/shelf.git
cd shelf
pip install -r requirements.txt
make setup                # dev deps, npm (Tailwind), Playwright Chromium
make dev                  # docker compose up -d --build
# or: DATA_DIR=./data-dev uvicorn app.main:app --reload
```

To change a dependency, edit `requirements.in` (or `requirements-dev.in`), run
`make lock`, and commit the `.in` file together with both regenerated
`requirements*.txt` locks. Never edit a `requirements*.txt` by hand.

Full details — running, testing, project layout, the rules that bite — are in
[docs/development.md](docs/development.md) and
[docs/architecture.md](docs/architecture.md).

## How PRs get merged here — please read this one

Shelf releases fast, sometimes **three times in a day**, and each release lands
on GitHub as one squashed commit that rewrites 20 or more files. That has a
consequence you did not cause and cannot see from the outside:

**A PR that sits for a few days will conflict, and the conflict is usually not
about your code.** It is your branch point being overwritten. When that happens
GitHub also cannot build a merge commit, so CI stops running and the PR looks
untested as well as stale. Neither is a judgement about the work.

One large cause of that has been removed: generated build output no longer
travels in a pull request, so two PRs that touch a template no longer collide
on the same rebuilt line. See the generated-files note under
[Before you submit](#before-you-submit).

What actually helps:

- **Branch from current `main`, and rebase rather than merge** if you are asked
  to. `git fetch origin && git rebase origin/main`.
- **One concern per PR.** A focused 40-line PR gets merged the same day. A
  roll-up of seven unrelated fixes cannot be reviewed as a unit, and if any one
  piece is wrong the whole thing waits — and by then it has conflicted.
- **Check it is not already fixed.** `main` moves faster than the release notes
  suggest. `git log --oneline -20` and a quick search for the symptom costs a
  minute and has saved whole PRs from being written against bugs fixed weeks
  earlier.
- **Claim an issue before you build.** Comment on it, or open one. I do a lot of
  work in private branches, and the only way you can know something is already
  in flight is if I tell you — so ask, and I will.
- **If the behaviour looks wrong, ask before changing it.** Some of what looks
  like a bug is deliberate, and the reasoning often lives in a code comment
  rather than the docs. One recent example: an unreadable barcode deliberately
  creates a placeholder row instead of being rejected, because the offline
  scanner drops a flushed code from its queue and rejecting it would silently
  lose a scan someone made in a shop. Worth a question first.

None of this applies to typo and docs fixes. Send those straight in.

## Before you submit

```bash
make test        # unit + integration tests
make test-e2e    # Playwright E2E tests (starts its own server)
make checks-fast check-lock check-lock-selftest check-deps check-licenses   # secret scan, CSRF lint, Alpine CSP lint, Python lint (ruff), lock check, dependency audit, license check
make test-sqlite     # if you changed SQL, an index or a query-plan test — the query plans on GitHub's SQLite (first run: needs gcc and the network)
make test-contract   # live UPC Item DB check (one lookup/run) — not needed for a PR
make css         # if you touched templates or Tailwind classes — to see your work; do NOT commit the result
```

Notes:

- Unit and E2E tests **cannot** run in a single pytest invocation — use the
  Make targets, not raw `pytest`.
- Any raw `fetch()` call in frontend JS must send the `X-CSRF-Token` header
  (`make check-csrf` enforces this).
- Never write a root-relative URL: `{{ base_path }}/browse` in a template,
  `shelfUrl('/api/x')` in a script (`make check-base-path` enforces this), so
  Shelf keeps working under a URL sub-path.
- Reads of `items` go through the `items_live` view and reads of `item_copies`
  through `copies_live`, never the physical tables (`make check-deleted`
  enforces both, matching `JOIN` as well as `FROM`). The same holds for every
  tenant table (`locations_live`, `tags_live`, …), and a write to a table with a
  `household_id` column names it or carries the household predicate — see
  `docs/architecture.md`, *Households*. Writes stay on the physical
  tables, and so do the few reads that exist to predict a UNIQUE violation —
  a trashed row still holds its unique slot (`GOTCHAS.md` G107).
- Templates must stay compatible with the Alpine.js CSP build
  (`make check-alpine`) — in particular, guard a chain with a ternary
  (`x ? x.prop.length : ''`), never `&&`, which the CSP build evaluates
  eagerly and which therefore throws instead of guarding.
- E2E tests fail if a page leaves an uncaught browser error behind, even when
  the test's own assertions pass.
- `MIGRATIONS` in `app/database.py` is append-only — never edit or reorder an
  existing entry. An entry may be a Python step; a table rebuild goes through
  the rebuild helper (`KeySpec` / `_rebuild_key`), never a hand-written
  `CREATE TABLE`.
- No CDN references — all JS and CSS is vendored in `static/`.
- **Four things are generated, and a pull request must not carry any of
  them:** `static/css/app.css` (the Tailwind build), the `SW_VERSION` constant
  in `static/sw.js`, the two test-count badges in `README.md`, and the compiled
  translation catalogs `app/locales/*/LC_MESSAGES/*.mo`. Run `make css`,
  `make badges` and `make i18n` as much as you like to see your work — just
  leave the result out of the commit. CI regenerates all four automatically,
  on the push to `main` that merges your PR — no maintainer step runs by hand
  in between.

  This is not tidiness. `app.css` is one minified line and `SW_VERSION` is one
  token, so any two pull requests that touch a template regenerate the same
  line from the same base and then conflict with each other — under every
  merge method, and through no fault of either author. The `.mo` files are
  the same problem in binary: every translation regenerates them, and two
  binary diffs cannot be merged or read.

  The `generated-output` check enforces it, and its message names each
  offending artefact and how to back it out: a `git checkout` command for
  `app.css` or a `.mo` (`git rm --cached` for a new one), and the value to
  restore for the other two, so the rest of your
  changes to those files are untouched. You may still edit `sw.js` and
  `README.md` freely — the rule is about those specific generated values, not
  about the files.
- UI text is translated with gettext (`docs/architecture.md`, Frontend). Mark 
  new text with `{{ _('...') }}` in templates, `i18n.gettext(...)` in Python and
  `t('...')` in JS, then run `make i18n` and commit the updated **`.po`** files,
  never the `.mo` (`make check-i18n` fails on a `.po` missing a marked string;
  CI compiles the `.mo` on `main`). It also fails on most text that is not marked
  at all; a line that is right as it is carries `i18n: ok — <reason>` in a comment
  ([what it checks](docs/development.md#rules-that-bite)). Leaving the untranslated `msgstr` empty
  is fine; the English shows until someone translates it. The one exception
  is the book-language names: `make i18n` fills an empty one from CLDR, and
  never replaces a translator's value. To translate, use
  [Weblate](https://hosted.weblate.org/engage/shelf-library/) in the browser,
  with no git needed; a pull request that edits the `.po` still works. Adding a language stays a
  change in this repository, not in Weblate, because a language Shelf does not
  list is never served. To add one, add its code to `SUPPORTED` and `LANGUAGE_NAMES` in `app/i18n.py` and to `LANGUAGES` 
  in `scripts/i18n.py`, then run `make i18n`. A language with variants takes its 
  script or region in gettext's form (`zh_Hans`, `pt_BR`); a region that stands 
  for a script goes in `ALIASES`.
  A language listed only in `scripts/i18n.py` can be translated on Weblate but is
  not offered in Shelf until it is added to `app/i18n.py`. Translators are
  credited by language in [TRANSLATORS.md](TRANSLATORS.md), written from the git
  history at each release.
- Phrase a translation so it doesn't depend on the reader's gender: Shelf doesn't
  ask for it, and the setup page runs before any user exists. Rewrite the
  sentence rather than pick a form ("Ti diamo il benvenuto", not "Benvenuto").
- `GOTCHAS.md` lists the project's known traps; skim the headings before
  touching migrations, Alpine components, covers or the service worker.

Add a line under `[Unreleased]` in `CHANGELOG.md` for anything user-visible.
The PR template asks which checks you ran; fill it in.

## License

By contributing, you agree that your contributions are licensed under
[AGPL-3.0](LICENSE).
