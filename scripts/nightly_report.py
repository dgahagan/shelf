#!/usr/bin/env python3
"""Report the nightly browser runs as one GitHub issue.

    CHROMIUM_RESULT=success FIREFOX_RESULT=failure GITHUB_SHA=... GITHUB_RUN_ID=... \\
        python scripts/nightly_report.py

Run by .github/workflows/nightly-e2e.yml, whose `report` job passes the result of
both suite jobs. Either one not green: open the issue, or comment on the one already
open, and name each engine's result. Both green: comment on it and close it.

The open issue is found by its exact title and its author, the Actions bot, so
an issue someone else files under the same title is never touched. A failed
`gh` call exits non-zero rather than being skipped. Stdlib and `gh` only.
"""

import json
import os
import subprocess
import sys

REPO = "dgahagan/shelf"
TITLE = "Nightly serial E2E run is failing"
BOT = "github-actions[bot]"
ENGINES = ("Chromium", "Firefox")
RESULTS = ("success", "failure", "cancelled", "skipped")
PER_PAGE = 100


def gh(run, *args: str) -> str:
    return run(["gh", "api", *args], check=True, capture_output=True, text=True).stdout


def open_issues(run) -> list[int]:
    """Numbers of the bot's open nightly issues, lowest first."""
    rows = json.loads(gh(run, "-X", "GET", f"repos/{REPO}/issues", "-f", "state=open",
                         "-f", f"creator={BOT}", "-f", f"per_page={PER_PAGE}"))
    if len(rows) >= PER_PAGE:
        raise ValueError(f"a full page of {PER_PAGE} open issues: cannot tell none from more")
    return sorted(row["number"] for row in rows
                  if row["title"] == TITLE
                  and (row.get("user") or {}).get("login") == BOT
                  and "pull_request" not in row)


def comment(run, number: int, text: str) -> None:
    gh(run, f"repos/{REPO}/issues/{number}/comments", "-f", f"body={text}")


def close(run, number: int) -> None:
    gh(run, "-X", "PATCH", f"repos/{REPO}/issues/{number}", "-f", "state=closed")


HINTS = {
    "Chromium": "Chromium runs the whole suite serially. A failure there usually means a test "
                "relies on rows that another test file left (GOTCHAS.md, G253), not a fault in Shelf.",
    "Firefox": "Firefox runs the tests marked `firefox`. A failure there that Chromium does not "
               "share may be a fault people meet in Firefox (GOTCHAS.md, G330). "
               "To repeat it: `make test-e2e-firefox`.",
}


def summary(results: dict[str, str]) -> str:
    return ", ".join(f"{engine}: {result}" for engine, result in results.items())


def body(results: dict[str, str], sha: str, link: str) -> str:
    hints = [HINTS[engine] for engine, result in results.items() if result != "success"]
    return "\n\n".join([
        f"{summary(results)}\nCommit: {sha}\nRun: {link}", *hints,
        "No release is blocked. The next night that is green in both closes this issue."])


def report(results: dict[str, str], sha: str, link: str, run=subprocess.run) -> None:
    found = open_issues(run)
    if all(result == "success" for result in results.values()):
        if not found:
            print("green, and no nightly issue is open: nothing to do")
        for number in found:
            comment(run, number, f"Passed in {' and '.join(results)} at {sha}. {link}")
            close(run, number)
            print(f"closed #{number}")
    elif found:
        comment(run, found[0], f"Still failing at {sha}. {summary(results)}. {link}")
        print(f"commented on #{found[0]}")
    else:
        gh(run, "-X", "POST", f"repos/{REPO}/issues", "-f", f"title={TITLE}",
           "-f", f"body={body(results, sha, link)}", "-f", f"assignees[]={REPO.split('/')[0]}")
        print("opened the nightly issue")


def main(env=os.environ, run=subprocess.run) -> int:
    results = {engine: env.get(f"{engine.upper()}_RESULT", "").strip() for engine in ENGINES}
    sha, run_id = env.get("GITHUB_SHA", "").strip(), env.get("GITHUB_RUN_ID", "").strip()
    for engine, result in results.items():
        if result not in RESULTS:
            print(f"{engine.upper()}_RESULT must be one of {', '.join(RESULTS)}, not {result!r}")
            return 1
    if not sha or not run_id:
        print("GITHUB_SHA and GITHUB_RUN_ID are required")
        return 1
    try:
        report(results, sha, f"https://github.com/{REPO}/actions/runs/{run_id}", run)
    except subprocess.CalledProcessError as error:
        print(f"gh failed ({error.returncode}): {error.stderr}")
        return 1
    except ValueError as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
