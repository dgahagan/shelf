#!/usr/bin/env python3
"""Open a GitHub issue for each language requested on Weblate.

    python scripts/language_requests.py            # open the missing issues
    python scripts/language_requests.py --dry-run  # only say what it would open

Weblate cannot add a language to Shelf (docs/development.md, Weblate), so a
request there only sends the maintainer an email. This reads the project's
public change history, which needs no token, and files one issue per language.

A language is skipped when it has a directory in app/locales/, or when an
issue with its title exists, open or closed: closing the issue declines the
request for good. The whole history is read every time, so a failed run loses
nothing. Any failed read exits non-zero before an issue is opened.

Run daily by .github/workflows/language-requests.yml. Stdlib and `gh` only.
"""

import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCALES = ROOT / "app" / "locales"
REPO = "dgahagan/shelf"
API = "https://hosted.weblate.org/api/"
LANGUAGE_REQUESTED = 49  # Weblate's change action
CHANGES = f"{API}projects/shelf-library/changes/?action={LANGUAGE_REQUESTED}&page_size=100"
MAX_PAGES = 20
TITLE = "Language request:"

# Both come from outside and go into an issue, so anything else is refused.
_CODE = re.compile(r"[A-Za-z]{2,3}(_[A-Za-z0-9]{2,8})*")
_USER = re.compile(r"[\w.@+-]{1,150}")


def fetch(url: str) -> dict:
    if not url.startswith(API):
        raise ValueError("Weblate returned a link outside its API")
    request = urllib.request.Request(url, headers={"User-Agent": "shelf-language-requests"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def requested(get=fetch) -> dict[str, list[str]]:
    """Language code -> the Weblate users who asked for it, oldest first."""
    changes = []
    url = CHANGES
    for _ in range(MAX_PAGES):
        page = get(url)
        changes += page["results"]
        url = page["next"]
        if not url:
            break
    else:
        raise ValueError(f"more than {MAX_PAGES} pages of language requests")
    found: dict[str, list[str]] = {}
    for change in sorted(changes, key=lambda c: c["timestamp"]):
        if change["action"] != LANGUAGE_REQUESTED:
            raise ValueError("Weblate ignored the action filter")
        code = str((change.get("details") or {}).get("language") or "").replace("-", "_")
        if not _CODE.fullmatch(code):
            print(f"skipped a request with an unusable language code: {code!r}")
            continue
        users = found.setdefault(code, [])
        user = urllib.parse.unquote((change.get("user") or "").rstrip("/").rsplit("/", 1)[-1])
        if _USER.fullmatch(user) and user not in users:
            users.append(user)
    return found


def language_name(code: str, get=fetch) -> str:
    name = str(get(f"{API}languages/{code}/").get("name") or "")
    return re.sub(r"[^\w ,()'-]", "", name)[:80] or code


def existing_titles(run=subprocess.run) -> list[str]:
    out = run(["gh", "issue", "list", "--repo", REPO, "--state", "all", "--limit", "1000",
               "--search", f'in:title "{TITLE}"', "--json", "title"],
              check=True, capture_output=True, text=True).stdout
    return [issue["title"] for issue in json.loads(out)]


def missing(requests: dict[str, list[str]], titles: list[str], locales: Path = LOCALES) -> list[str]:
    """The requested codes with neither a catalog nor an issue."""
    have = {p.name.lower() for p in locales.iterdir() if p.is_dir()}
    return [code for code in requests
            if code.lower() not in have
            and not any(t.startswith(TITLE) and t.lower().endswith(f"({code.lower()})") for t in titles)]


def body(code: str, name: str, users: list[str]) -> str:
    # Weblate names are not GitHub names, so they stay in backticks: no mention.
    who = ", ".join(f"`{u}`" for u in users) or "a Weblate user"
    return f"""{who} asked on [Weblate](https://hosted.weblate.org/projects/shelf-library/) to translate Shelf into {name} (`{code}`).

Weblate cannot add a language by itself. To accept:

- [ ] Add `"{code}"` to `LANGUAGES` in `scripts/i18n.py` and run `make i18n`
- [ ] Commit the new `.po` files, not the `.mo`
- [ ] After the merge, check that {name} is listed on Weblate and tell the requester
- [ ] Once enough is translated, add it to `SUPPORTED` and `LANGUAGE_NAMES` in `app/i18n.py`

To decline, close this issue. It is not opened again.
"""


def main(argv: list[str]) -> int:
    requests = requested()
    todo = missing(requests, existing_titles())
    named = [(code, language_name(code)) for code in todo]
    for code, name in named:
        title = f"{TITLE} {name} ({code})"
        if "--dry-run" in argv:
            print(f"would open: {title}\n\n{body(code, name, requests[code])}")
            continue
        subprocess.run(["gh", "issue", "create", "--repo", REPO, "--title", title,
                        "--body", body(code, name, requests[code])], check=True)
    print(f"{len(requests)} language(s) requested, {len(todo)} without a catalog or an issue")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
