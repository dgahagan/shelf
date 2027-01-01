SHELL := /bin/bash
DATE  ?= $(shell date +%Y-%m-%d)
export DATE
DOCS  := reports
MODEL ?= claude-sonnet-4-6

# Test invocation flags. Quiet by default: `make test` output is read far more
# often by agents than by humans, and one PASSED line per test (917 and rising)
# buries the failures that actually matter. Use `make test-verbose` for the
# per-test roll-call.
PYTEST_FLAGS ?= -q --tb=short --no-header
# --dist loadfile keeps a whole test file on one worker: tests/conftest.py
# rebinds module-level path constants, so per-file affinity is the conservative
# split. Never add -p no:cacheprovider here — test-fast's --lf needs the cache.
PYTEST_PAR   ?= -n auto --dist loadfile

.PHONY: setup css test test-verbose test-fast test-cov test-e2e test-e2e-par test-e2e-firefox test-contract test-all test-sqlite \
        check-deps check-licenses check-secrets check-conflicts check-csrf check-alpine check-sw-version check-tests check-ruff check-deleted check-base-path check-colours check-i18n i18n translators check-workflows check-actions check-dockerhub \
        badges check-badges check-roadmap lock lock-upgrade check-lock check-lock-selftest \
        pin-base check-base-image \
        checks checks-fast \
        report-review report-security report-test reports \
        qa fix verify release-check status \
        install-playwright install-hooks \
        dev dev-down dev-logs seed-dev release

# NOTE: This Makefile must be run from within shelf/ (cd shelf && make ...).
# Running via `make -C shelf` will break targets that use git commands.

# ---------------------------------------------------------------------------
# One-time setup
# ---------------------------------------------------------------------------

setup:
	pip install -r requirements-dev.txt
	npm install
	playwright install chromium
	@echo "=== Setup complete ==="

# ---------------------------------------------------------------------------
# Frontend assets
# ---------------------------------------------------------------------------

# Rebuild the committed Tailwind stylesheet after changing templates,
# static/js, or static/css/input.css (theme + sources). Resolves tailwind from node_modules
# (version pinned in package.json) rather than re-fetching it over the network
# on every invocation — run `npm install` / `make setup` first.
# app.css is precached by the service worker, so a rebuild must rename its
# cache or browsers keep serving the stale copy. Stamping SW_VERSION from the
# precache digest here is what makes that automatic (scripts/stamp_sw_version.py).
css:
	npx @tailwindcss/cli -i static/css/input.css -o static/css/app.css --minify
	python scripts/stamp_sw_version.py

# UI catalogs (app/i18n.py). Extracts every marked string into each
# app/locales/<lang>/LC_MESSAGES/*.po and recompiles the committed .mo files.
# Run it after adding or changing UI text, translate the new entries, run it again.
# Empty book-language names (BOOK_LANGS) are filled from CLDR; a translator's value wins.
i18n:
	python scripts/i18n.py update
	python scripts/i18n.py compile

# TRANSLATORS.md, from git history: who added translated text, by language.
# Needs a full clone of dgahagan/shelf: HISTORY=<path> names one, else this checkout.
translators:
	python scripts/translators.py $(if $(HISTORY),--history $(HISTORY))

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

# TEST_SHARD=1/2 runs the first of two slices of whole files, as CI does; unset,
# this is the whole suite.
test:
	python -m pytest tests/ --ignore=tests/e2e --ignore=tests/contract -m "not live" $(PYTEST_FLAGS) $(PYTEST_PAR) $(if $(TEST_SHARD),--shard=$(TEST_SHARD))

# Line coverage of app/ over the unit suite, missing lines listed per file.
# Not on any gate: it reports, it never fails a build.
test-cov:
	python -m pytest tests/ --ignore=tests/e2e --ignore=tests/contract -m "not live" $(PYTEST_FLAGS) $(PYTEST_PAR) \
		--cov=app --cov-report=term-missing:skip-covered

# Per-test roll-call, for when a human is reading the output.
test-verbose:
	python -m pytest tests/ --ignore=tests/e2e --ignore=tests/contract -v --tb=short

# Inner fix loop: re-run only what failed last time. Stays parallel because
# --lf falls back to the *whole* suite when nothing failed last run, and a
# serial fallback there costs 97s instead of 17s. (--lf is a collection-time
# filter, so it composes fine with xdist — don't add -x, which does not.)
test-fast:
	python -m pytest tests/ --ignore=tests/e2e --ignore=tests/contract $(PYTEST_FLAGS) $(PYTEST_PAR) --lf

# E2E_SHARD=2/6 runs the second of six consecutive slices, one server per
# slice. CI runs all six as parallel jobs; unset, this is the whole suite.
test-e2e:
	python -m pytest tests/e2e/ $(PYTEST_FLAGS) -m "e2e and not live" $(if $(E2E_SHARD),--shard=$(E2E_SHARD))

# The same suite across workers: each worker boots its own session server and
# database, and --dist loadfile keeps a file's tests on one worker, so a file
# sees its own earlier tests' rows and those of the files that worker ran
# before it. ~7 min against ~50 serial at 8 workers on a 16-core host. A file that reads or wipes the
# WHOLE library must bring its own server (tests/e2e/test_archive.py shows how).
# This is the local form at boundaries, for the final run and at release. CI
# runs six serial slices of `test-e2e` on a push or a pull request, and the
# whole suite serially once a night, which finds a clash between slices (G253).
E2E_WORKERS ?= 8
test-e2e-par:
	python -m pytest tests/e2e/ $(PYTEST_FLAGS) -m "e2e and not live" -n $(E2E_WORKERS) --dist loadfile

# The tests marked `firefox`, in Firefox, serially. The nightly run on GitHub does
# this too. The browser is not part of `make setup`: `python -m playwright install
# firefox`. E2E_BROWSER=firefox runs any other browser test in it.
test-e2e-firefox:
	E2E_BROWSER=firefox python -m pytest tests/e2e/ $(PYTEST_FLAGS) -m "e2e and firefox and not live"

# The live contract check for the UPC Item DB stub's recording. Spends one
# trial-tier lookup per run (100/day); run at release, never on a gate
# (#123). A skip means the quota was already spent — read the reason.
test-contract:
	python -m pytest tests/contract/ $(PYTEST_FLAGS) -m live -rs

test-all: test test-e2e

# The query-plan tests on SQLite 3.45.1, the one GitHub's runners have. A step
# before a push, not part of checks-fast: the first run needs the network (and
# gcc) to build that library into .temp/.
test-sqlite:
	python scripts/run_on_ci_sqlite.py

# ---------------------------------------------------------------------------
# Dependency locks
# ---------------------------------------------------------------------------
# requirements.txt and requirements-dev.txt are GENERATED from the .in files by
# uv; never edit them by hand. The dev lock is compiled constrained by the
# runtime lock so shared transitives resolve to one version.
#
# Every lock target compiles in a temp dir over COPIES of the committed locks
# with their --hash= lines stripped (LOCK_IN_TMP). uv reads an existing -o file
# as preferences: the versions it keeps are what stop an empty target taking the
# newest release of every transitive, and the hashes it would keep verbatim are
# why they are stripped, so every hash is fetched fresh from the index (G159).
# lock/lock-upgrade copy the result back only after both compiles succeed, so a
# failed or offline run leaves the committed locks untouched. The compile runs
# inside the temp dir with relative paths because uv writes the -c path into the
# dev lock's "via" comments.
UV_COMPILE = python -m uv pip compile --universal --python-version 3.12 --generate-hashes --quiet --custom-compile-command "make lock"
LOCK_DIR ?= .

# $(1) = directory holding the four files, $(2) = extra compile flags. Leaves
# the shell open with the fresh locks in $$tmp; each caller appends its tail.
LOCK_IN_TMP = set -e; tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	cp "$(1)/requirements.in" "$(1)/requirements-dev.in" "$$tmp/"; \
	for f in requirements.txt requirements-dev.txt; do \
	  if [ -f "$(1)/$$f" ]; then sed -e '/^ *--hash=/d' -e 's/ \\$$//' "$(1)/$$f" > "$$tmp/$$f"; \
	  else : > "$$tmp/$$f"; fi; \
	done; \
	(cd "$$tmp" && $(UV_COMPILE) $(2) requirements.in -o requirements.txt && \
	 $(UV_COMPILE) $(2) requirements-dev.in -c requirements.txt -o requirements-dev.txt)

lock:
	@$(call LOCK_IN_TMP,.,); cp "$$tmp/requirements.txt" "$$tmp/requirements-dev.txt" .

lock-upgrade:
	@$(call LOCK_IN_TMP,.,--upgrade); cp "$$tmp/requirements.txt" "$$tmp/requirements-dev.txt" .

check-lock:
	@$(call LOCK_IN_TMP,$(LOCK_DIR),); \
	diff -u "$(LOCK_DIR)/requirements.txt" "$$tmp/requirements.txt" && \
	diff -u "$(LOCK_DIR)/requirements-dev.txt" "$$tmp/requirements-dev.txt" || \
	{ echo "ERROR: a lock is not what 'make lock' produces. Run 'make lock' and commit both .txt files."; \
	  echo "Causes: a .in edit that was not relocked; a hand-edited --hash= line; or PyPI added a file to a version already pinned (not caused by your change)."; exit 1; }

# The Dockerfile's base image is pinned by digest; these two keep the pin
# current. The tag stays in the FROM line as the record of what the digest
# stands for, and both targets read it from there. The digest is the image
# INDEX digest, not one platform's manifest: docker-publish.yml builds
# linux/amd64 and linux/arm64 from this Dockerfile, and an amd64 manifest
# digest would break the arm64 build. check-base-image needs Docker Hub, so it
# is in `make checks` and NOT in checks-fast or CI: upstream republishes the
# tag every few days, which would turn unrelated pull requests red.
# A failed lookup fails the check with its own message, never as a pass. A
# lookup only counts when its whole output is ONE digest line: a warning
# beside the digest would otherwise read as drift and break pin-base's sed.
DOCKERFILE ?= Dockerfile
BASE_REF = set -e; \
	from=$$(grep -m1 -E '^FROM[[:space:]]' "$(DOCKERFILE)" | awk '{print $$2}'); \
	ref=$${from%%@*}; pinned=""; \
	case "$$from" in *@*) pinned=$${from\#*@};; esac; \
	if ! got=$$(docker buildx imagetools inspect "$$ref" --format '{{.Manifest.Digest}}' 2>&1) || \
	   ! printf '%s\n' "$$got" | awk 'NR == 1 && /^sha256:[0-9a-f]+$$/ && length($$0) == 71 { ok = 1 } END { exit !(ok && NR == 1) }'; then \
	  echo "ERROR: could not resolve $$ref (registry unreachable, rate-limited, or the tag does not exist) — the pin was NOT checked."; \
	  echo "$$got" | head -3; exit 1; fi

pin-base:
	@$(BASE_REF); \
	if [ "$$pinned" = "$$got" ]; then echo "pin-base: $$ref is already pinned to $$got"; exit 0; fi; \
	sed -i "0,/^FROM[[:space:]]/s|^FROM[[:space:]].*|FROM $$ref@$$got|" "$(DOCKERFILE)"; \
	echo "pin-base: pinned $$ref to $$got — commit $(DOCKERFILE)."

check-base-image:
	@$(BASE_REF); \
	if [ "$$pinned" != "$$got" ]; then \
	  echo "ERROR: $(DOCKERFILE) pins $$ref to $${pinned:-<no digest>}, but the tag now points at $$got."; \
	  echo "Run 'make pin-base' and commit the Dockerfile."; exit 1; fi; \
	echo "check-base-image: $$ref is pinned to its current digest ($$got)."

# Proves check-lock can fail: a clean copy must pass, then one invented digest
# must turn it red WITH that digest in the diff, so a network error cannot pass
# as a caught mutation (G108). Output goes to files, never a pipe (G63).
check-lock-selftest:
	@set -e; d=$$(mktemp -d); trap 'rm -rf "$$d"' EXIT; \
	cp requirements.in requirements-dev.in requirements.txt requirements-dev.txt "$$d/"; \
	if ! $(MAKE) --no-print-directory -s check-lock LOCK_DIR="$$d" > "$$d/base.log" 2>&1; then \
	  cat "$$d/base.log"; echo "ERROR: check-lock fails on an unmodified copy, so the self-test proves nothing. Fix that first."; exit 1; fi; \
	h=$$(grep -om1 'sha256:[0-9a-f]*' "$$d/requirements.txt"); bad="$${h%?}0"; [ "$$bad" != "$$h" ] || bad="$${h%?}1"; \
	sed -i "s/$$h/$$bad/" "$$d/requirements.txt"; \
	if $(MAKE) --no-print-directory -s check-lock LOCK_DIR="$$d" > "$$d/mut.log" 2>&1; then rc=0; else rc=$$?; fi; \
	if [ "$$rc" -eq 0 ] || ! grep -q "$$bad" "$$d/mut.log"; then \
	  cat "$$d/mut.log"; echo "ERROR: check-lock passed a lock with an invented hash — the hash check is broken (G159)."; exit 1; fi; \
	echo "check-lock-selftest: an invented hash was caught."

# ---------------------------------------------------------------------------
# Static checks
# ---------------------------------------------------------------------------

check-deps:
	@mkdir -p $(DOCS)
	set -o pipefail && pip-audit -r requirements.txt --require-hashes --disable-pip --desc 2>&1 | tee $(DOCS)/dep-audit-$(DATE).txt

check-licenses:
	@mkdir -p $(DOCS)
	pip-licenses --format=markdown --with-urls --order=license 2>&1 | tee $(DOCS)/licenses-$(DATE).md

# A real gate, not a print statement: `git grep` exits 0 when it *finds*
# something, so the previous `git grep ... || echo` recipe passed whether or not
# it matched -- and it did match twice. Both were false positives, which is why
# the value pattern is narrow: a plausible literal secret has no spaces, braces
# or parens, so `data-token="{{ sl.token }}"` (a Jinja placeholder) and
# `indexOf('csrf_token=') === 0` (a quote boundary) no longer trip it, while an
# actual pasted key still does. Case-insensitive: the original recipe was
# not, so a literal in an API_TOKEN or SECRET constant walked straight past.
# Markdown is scanned too: a pasted key lands in a README or a docs page more
# readily than in source. The tests/ exclusion stays because fixtures need
# fake-looking token values.
check-secrets:
	@echo "Scanning tracked files for hardcoded secrets..."
	@if git grep -niE '(password|secret|token|api_key)\s*=\s*["'"'"'][A-Za-z0-9_./+-]{8,}["'"'"']' \
		-- ':!tests/' ':!requirements*.txt'; then \
		echo "ERROR: hardcoded secret literal(s) above. Move them to .env or the encrypted settings table."; \
		exit 1; \
	else \
		echo "No hardcoded secrets found."; \
	fi

# A merge that stopped leaves marker lines, and `git add` takes them.
check-conflicts:
	python scripts/check_conflict_markers.py

# Every URL Shelf emits carries SHELF_BASE_PATH (#165).
check-base-path:
	python scripts/check_base_path.py

# A page names the theme's colours; a fixed one is right in one theme only.
check-colours:
	python scripts/check_colours.py

# A raw fetch() write sends the CSRF token, and an event stream opens through
# shelfStream(), which names the page's owner.
check-csrf:
	python scripts/check_csrf_fetch.py

# Every read of items or item_copies in app/ must go through its TEMP view
# (app/database.py::get_db() creates items_live and copies_live on every
# connection), never the physical table directly — a direct read sees
# soft-deleted rows, and for item_copies a live-item's trashed copy too.
# Catches both FROM items/item_copies and JOIN items/item_copies; the latter
# has no FROM items anywhere in some files (app/routers/checkouts.py), so a
# lint that only looked for FROM would miss it silently.
# Households 1a widened it to every tenant table in its map: a read goes
# through the table's scoped *_live view, an INSERT into a direct table names
# household_id, and an UPDATE or DELETE on one carries the household predicate.
check-deleted:
	python scripts/check_items_live.py

check-alpine:
	python scripts/check_alpine_csp.py

check-sw-version:
	python scripts/stamp_sw_version.py --check

check-tests:
	python scripts/check_test_conventions.py

# Python lint: syntax errors, unused imports/variables, redefinitions (ruff.toml).
check-ruff:
	python -m ruff check app tests scripts

# Every marked UI string is in each .po, and each committed .mo matches its .po
# (a stale .mo is only advisory on a pull-request build; main's restamp job recompiles it).
# Text that is not marked at all is refused too: scripts/i18n_text.py.
check-i18n:
	python scripts/i18n.py --check

# README's two test-count badges are generated from `pytest --co`, never
# hand-edited — the same rule as sw.js's SW_VERSION. Add a test, run this.
# Both targets refuse a suite that lost more than 5% of its tests; if they were
# removed on purpose, `make badges SHRINK=1` accepts the fall once.
badges:
ifeq ($(strip $(SHRINK)),1)
	python scripts/stamp_test_badges.py --shrink
else
	python scripts/stamp_test_badges.py
endif

check-badges:
	python scripts/stamp_test_badges.py --check

# docs/roadmap.md is a projection of the private .devdocs/ROADMAP.md; the map in
# .devdocs ties them together. Skips itself in a public clone, where .devdocs
# (a symlink into the private repo) does not exist.
check-roadmap:
	python scripts/check_roadmap_map.py

# Lint .github/workflows/: every action pinned by commit SHA with an exact
# version comment, Python/Node set once per workflow (Python equal to the
# Dockerfile's), and a time limit on every job.
check-workflows:
	python scripts/check_workflows.py

# Proves each pinned action against its release tag: asks GitHub (git
# ls-remote) what every `# vX.Y.Z` comment points at and compares it with the
# pinned SHA, after running the check-workflows rules. It needs the network,
# so it is in `make checks` and NOT in checks-fast or CI. An exact tag does not
# move, so red means a typo or a re-tagged release; both are stop conditions,
# not something to re-pin until green. A failed lookup fails with its own
# message ("the pin was NOT checked"), never as a pass.
check-actions:
	python scripts/check_workflows.py --resolve

# The publish step cuts the Docker Hub page text at 25,000 bytes and reports
# nothing; this is red a little before that.
check-dockerhub:
	python scripts/check_dockerhub_text.py

# Instant, offline lints — the inner-loop target.
checks-fast: check-secrets check-conflicts check-csrf check-base-path check-colours check-deleted check-alpine check-sw-version check-tests check-ruff check-badges check-roadmap check-i18n check-workflows check-dockerhub

# Everything, including the network-bound pip-audit and the dated report files.
# Keep this the full set for running by hand. The release procedure in
# ../CLAUDE.md step 1 lists its targets by name and does not call this one, so
# a new network check must also be added to that list.
checks: checks-fast check-lock check-lock-selftest check-deps check-licenses check-base-image check-actions

# ---------------------------------------------------------------------------
# Claude agent reports
# ---------------------------------------------------------------------------

report-review:
	@mkdir -p $(DOCS)
	@test ! -f $(DOCS)/CODE_REVIEW_$(DATE).md || (echo "WARN: $(DOCS)/CODE_REVIEW_$(DATE).md already exists — use 'make FORCE=1 report-review' to overwrite"; [ "$(FORCE)" = "1" ] || exit 1)
	@output=$$(claude --model $(MODEL) --max-turns 30 --allowedTools "Write,Edit,Read,Glob,Grep,Bash" -p \
		"Review the shelf/ codebase. Write a comprehensive code review report to shelf/reports/CODE_REVIEW_$(DATE).md. \
		Use these severity levels: CRITICAL (security/data-loss), HIGH (correctness/reliability), MEDIUM (maintainability), LOW (style/nits)." \
		2>&1); echo "$$output"; \
	if echo "$$output" | grep -q "Reached max turns"; then \
		echo "ERROR: report-review hit max turns — report may be incomplete"; exit 1; \
	fi
	@test -f $(DOCS)/CODE_REVIEW_$(DATE).md || (echo "ERROR: report-review produced no output file"; exit 1)

report-security:
	@mkdir -p $(DOCS)
	@test ! -f $(DOCS)/SECURITY_AUDIT_$(DATE).md || (echo "WARN: $(DOCS)/SECURITY_AUDIT_$(DATE).md already exists — use 'make FORCE=1 report-security' to overwrite"; [ "$(FORCE)" = "1" ] || exit 1)
	@output=$$(claude --model $(MODEL) --max-turns 30 --allowedTools "Write,Edit,Read,Glob,Grep,Bash" -p \
		"Audit the shelf/ codebase for security issues. Write findings to shelf/reports/SECURITY_AUDIT_$(DATE).md. \
		Use these severity levels: CRITICAL (security/data-loss), HIGH (correctness/reliability), MEDIUM (maintainability), LOW (style/nits)." \
		2>&1); echo "$$output"; \
	if echo "$$output" | grep -q "Reached max turns"; then \
		echo "ERROR: report-security hit max turns — report may be incomplete"; exit 1; \
	fi
	@test -f $(DOCS)/SECURITY_AUDIT_$(DATE).md || (echo "ERROR: report-security produced no output file"; exit 1)

report-test:
	@mkdir -p $(DOCS)
	@test ! -f $(DOCS)/TEST_AUDIT_$(DATE).md || (echo "WARN: $(DOCS)/TEST_AUDIT_$(DATE).md already exists — use 'make FORCE=1 report-test' to overwrite"; [ "$(FORCE)" = "1" ] || exit 1)
	@output=$$(claude --model $(MODEL) --max-turns 30 --allowedTools "Write,Edit,Read,Glob,Grep,Bash" -p \
		"Audit test coverage for shelf/. Identify gaps and write findings to shelf/reports/TEST_AUDIT_$(DATE).md. \
		Use these severity levels: CRITICAL (security/data-loss), HIGH (correctness/reliability), MEDIUM (maintainability), LOW (style/nits)." \
		2>&1); echo "$$output"; \
	if echo "$$output" | grep -q "Reached max turns"; then \
		echo "ERROR: report-test hit max turns — report may be incomplete"; exit 1; \
	fi
	@test -f $(DOCS)/TEST_AUDIT_$(DATE).md || (echo "ERROR: report-test produced no output file"; exit 1)

reports:
	$(MAKE) -j3 report-review report-security report-test

# ---------------------------------------------------------------------------
# Full QA pipeline (Pass 1)
# ---------------------------------------------------------------------------

qa: test-all checks reports
	@echo ""
	@echo "=== QA COMPLETE ==="
	@echo "Reports in $(DOCS)/. Review them, then run: make fix"

# ---------------------------------------------------------------------------
# Fix & verify (Pass 2)
# ---------------------------------------------------------------------------

fix:
	@output=$$(claude --model $(MODEL) --max-turns 75 --allowedTools "Write,Edit,Read,Glob,Grep,Bash" -p \
		"Read the latest audit reports in $(DOCS)/ (CODE_REVIEW, SECURITY_AUDIT, TEST_AUDIT). \
		Fix all critical and high severity issues. Skip low/info items unless trivial. \
		Write tests for any code you change. \
		When done, write a summary of all changes to $(DOCS)/FIX_SUMMARY_$(DATE).md." \
		2>&1); echo "$$output"; \
	if echo "$$output" | grep -q "Reached max turns"; then \
		echo "WARNING: Fix agent hit turn limit — fixes may be incomplete"; \
	fi
	@echo ""; echo "=== Changes made by fix agent ==="; git diff --stat || true
	$(MAKE) verify

verify: test-all
	@echo "=== VERIFICATION PASSED ==="

# ---------------------------------------------------------------------------
# Dev instance management
# ---------------------------------------------------------------------------

PROD_DIR ?= $(HOME)/shelf-prod

dev:
	docker compose up -d --build

dev-down:
	docker compose down

dev-logs:
	docker compose logs -f

seed-dev:
	@test -f $(PROD_DIR)/data/shelf.db || (echo "ERROR: No prod DB at $(PROD_DIR)/data/shelf.db"; exit 1)
	mkdir -p data-dev/covers
	cp $(PROD_DIR)/data/shelf.db data-dev/shelf.db
	cp -r $(PROD_DIR)/data/covers/ data-dev/covers/ 2>/dev/null || true
	@echo "Dev data seeded from prod. Certs will auto-generate on first run."

release:
	docker build -t shelf:prod .
	@echo ""
	@echo "Tagged shelf:prod. To deploy:"
	@echo "  cd $(PROD_DIR) && ./upgrade.sh"

# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

status:
	@echo "=== QA Pipeline Status ==="
	@echo ""
	@echo "Reports:"
	@for prefix in CODE_REVIEW SECURITY_AUDIT TEST_AUDIT; do \
		latest=$$(ls -1t $(DOCS)/$${prefix}_*.md 2>/dev/null | head -1); \
		if [ -n "$$latest" ]; then \
			echo "  $$prefix: $$latest"; \
		else \
			echo "  $$prefix: (none)"; \
		fi; \
	done
	@echo ""
	@echo "Last test run:"
	@python -m pytest tests/ --ignore=tests/e2e --tb=no -q 2>/dev/null | tail -1 || echo "  (no test results)"

# ---------------------------------------------------------------------------
# Aliases
# ---------------------------------------------------------------------------

release-check: qa

# ---------------------------------------------------------------------------
# Legacy aliases (kept for backwards compatibility)
# ---------------------------------------------------------------------------

install-playwright: setup

install-hooks:
	@echo '#!/bin/bash' > ../.git/hooks/pre-push
	@echo 'cd shelf && make test-all' >> ../.git/hooks/pre-push
	@chmod +x ../.git/hooks/pre-push
	@echo "Pre-push hook installed."
