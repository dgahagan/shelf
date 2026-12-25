#!/usr/bin/env python3
"""Derive README.md's test-count badges from what pytest actually collects.

The two shields.io badges in README.md quote a number of tests each suite
carries. A hand-maintained number is the failure class this repo keeps paying
for -- one fact written down in a second place, drifting silently the moment
someone adds a test -- so these are generated, never hand-edited, exactly like
static/sw.js's SW_VERSION.

The counts come from `pytest --co`, not from a run: collection is offline and
takes seconds. The badge therefore asserts "this suite contains N tests", which
is a fact about the tree. Whether they *pass* is what the CI badge beside them
already says, and duplicating that here would let the two disagree. A collection
that fails is refused: pytest still prints the count of what it did collect.

    python scripts/stamp_test_badges.py            # rewrite README.md if stale
    python scripts/stamp_test_badges.py --check    # exit 1 if stale, write nothing
    python scripts/stamp_test_badges.py --shrink   # accept a large fall, once

`make badges` stamps it; `make check-badges` (in `make checks-fast`) verifies
it, so a badge that lies fails the gate rather than shipping.

**The badge is also the floor.** When either suite collects more than 5% fewer
tests than its badge says, the stamp and `--check` both refuse and write
nothing. Without that, a lost directory of tests would be restamped into a
smaller number and nobody would see it. Every restamp moves the floor, so there
is no second number to keep. A fall on purpose is accepted with
`make badges SHRINK=1`; the smaller badge is then the new floor. The floor holds
on a pull request too: an old badge is expected there, a suite that lost a
twentieth of its tests is not.

**The staleness check is advisory on a pull-request CI build, and only there.**
It is unsatisfiable in that context, which is different from being inconvenient:
a PR that adds a test makes the badge stale, and a PR that *restamps* the badge
collides with every other PR that restamps, on one line of README. A batch of
otherwise-disjoint PRs would become mutually unmergeable -- measured 2026-09-01,
when 25 community PRs arrived at once and all of them went red here and nowhere
else. The two community PRs before that batch (#52, #53, both 2026-08-28) each
restamped the badge to get green, which worked only because they landed weeks
apart. So on `pull_request` the check reports and returns 0; on push to main, and
everywhere local, it still fails. Main is where the person who *can* restamp is.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# scripts/ is not a package -- tests load this script standalone via
# importlib.util.spec_from_file_location, which skips sys.path[0] entirely.
# Put the script's own directory on the path so `import ci_context` resolves
# under both that loader and a direct `python scripts/stamp_test_badges.py`.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_context import staleness_is_enforceable  # noqa: E402

README_PATH = ROOT / "README.md"

# (badge slug in the shields URL, pytest argv). The slug is the anchor: it is
# what makes the badge greppable and what these regexes key off.
SUITES = (
    ("unit%20tests", ["tests/", "--ignore=tests/e2e", "--ignore=tests/contract"]),
    ("e2e%20tests", ["tests/e2e/", "-m", "e2e"]),
)

# The share of a suite's badge that must still be collected, in percent.
_FLOOR_PERCENT = 95

_COLLECTED_RE = re.compile(r"^(\d+) tests? collected", re.M)


class BadgeParseError(Exception):
    """A count could not be read, from README.md or from pytest."""


def _badge_re(slug):
    """Match the count inside one badge URL, e.g. `unit%20tests-1521%20passing`."""
    return re.compile(rf"({re.escape(slug)}-)(\d+)(%20passing)")


def collect_count(pytest_args):
    """Return the number of tests pytest collects for one suite."""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *pytest_args, "--co", "-q",
         "-p", "no:cacheprovider"],
        cwd=ROOT, capture_output=True, text=True,
    )
    if proc.returncode != 0:
        # pytest prints "N tests collected, 1 error" for a file it cannot
        # import, so the number alone would be believed.
        raise BadgeParseError(
            f"pytest --co failed for {' '.join(pytest_args)} (exit "
            f"{proc.returncode}), so its count is not complete. Repair the "
            f"collection first:\n{proc.stdout[-2000:]}{proc.stderr[-2000:]}"
        )
    match = _COLLECTED_RE.search(proc.stdout)
    if not match:
        raise BadgeParseError(
            f"pytest --co printed no 'N tests collected' line for "
            f"{' '.join(pytest_args)} (exit {proc.returncode}). Collection "
            f"itself is probably broken:\n{proc.stdout[-2000:]}{proc.stderr[-2000:]}"
        )
    return int(match.group(1))


def stamp(check_only=False, shrink=False):
    src = README_PATH.read_text()
    badges = []
    for slug, pytest_args in SUITES:
        match = _badge_re(slug).search(src)
        if not match:
            raise BadgeParseError(
                f"Could not find a `{slug}-<n>%20passing` badge in {README_PATH} "
                "— the parsing regex in scripts/stamp_test_badges.py no longer "
                "matches the README. Update the regex or the badge (or this "
                "tripwire is silently disarmed)."
            )
        badges.append((slug, pytest_args, int(match.group(2))))

    counts = [(slug, current, collect_count(pytest_args))
              for slug, pytest_args, current in badges]

    lost = [
        f"{slug.replace('%20', ' ')}: badge says {current}, pytest collects {actual}"
        for slug, current, actual in counts
        if actual * 100 < current * _FLOOR_PERCENT
    ]
    if lost and not shrink:
        print(f"A suite lost more than {100 - _FLOOR_PERCENT}% of its tests:",
              file=sys.stderr)
        for line in lost:
            print(f"  {line}", file=sys.stderr)
        print("\nFind out where they went. If they were removed on purpose, run "
              "`make badges SHRINK=1` and commit README.md.", file=sys.stderr)
        return 1

    updated = src
    stale = []
    for slug, current, actual in counts:
        if current != actual:
            stale.append(f"{slug.replace('%20', ' ')}: badge says {current}, "
                         f"pytest collects {actual}")
        updated = _badge_re(slug).sub(rf"\g<1>{actual}\g<3>", updated, count=1)

    if check_only:
        if stale:
            print("Test-count badges are stale:", file=sys.stderr)
            for line in stale:
                print(f"  {line}", file=sys.stderr)
            if not staleness_is_enforceable():
                # Advisory here by design -- see the module docstring. Say so
                # loudly: a tripwire that goes quiet is worse than one that
                # fails, because nobody learns it stopped watching.
                print("\nADVISORY on a pull-request build: this cannot be "
                      "satisfied here, because a restamp in each PR would "
                      "collide across the batch. CI runs `make badges` once, "
                      "automatically, in the `restamp` job on the push to "
                      "main. Enforced on push to main and locally.",
                      file=sys.stderr)
                return 0
            print("\nRun `make badges` and commit README.md.", file=sys.stderr)
            return 1
        print("Test-count badges: README matches collection.")
        return 0

    if updated != src:
        README_PATH.write_text(updated)
        for line in stale:
            print(f"Restamped — {line}")
    else:
        print("Test-count badges already current.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="exit 1 if the badges are stale; write nothing")
    parser.add_argument("--shrink", action="store_true",
                        help="accept a fall of more than 5%% this once")
    args = parser.parse_args()
    if args.check and args.shrink:
        parser.error("--shrink is for a stamp; a check always holds the floor")
    try:
        return stamp(check_only=args.check, shrink=args.shrink)
    except BadgeParseError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
