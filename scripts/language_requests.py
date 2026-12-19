#!/usr/bin/env python3
"""Open a GitHub issue for each language requested on Weblate, and tell the
requester on Weblate once the language is open.

    python scripts/language_requests.py            # open issues, post welcomes
    python scripts/language_requests.py --dry-run  # only say what it would do

Weblate cannot add a language to Shelf (docs/development.md, Weblate), so a
request there only sends the maintainer an email. This reads the project's
public change history, which needs no token, and files one issue per language.

A language is skipped when it has a directory in app/locales/, or when an
issue with its title exists, open or closed: closing the issue declines the
request for good. The whole history is read every time, so a failed run loses
nothing. Any failed read exits non-zero before an issue is opened.

Once a requested language is listed on Weblate, the requesters are mentioned
in one comment on its first string, which makes Weblate notify them. A
language is welcomed once: the comment history of its translation is read
first, and a comment holding WELCOME means it was done. Posting needs
WEBLATE_TOKEN; reading never does. With a welcome due and no token, the run
fails, so a missing secret is seen rather than a requester missed.

Run daily by .github/workflows/language-requests.yml. Stdlib and `gh` only.
"""

import functools
import json
import os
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
PROJECT = f"{API}projects/shelf-library/"
LANGUAGE_REQUESTED = 49  # Weblate's change actions
COMMENT_ADDED = 3
CHANGES = f"{API}projects/shelf-library/changes/?action={LANGUAGE_REQUESTED}&page_size=100"
MAX_PAGES = 20
TITLE = "Language request:"
WELCOME = "is now open for translation"  # finds an earlier welcome: keep it in the text

# Both come from outside and go into an issue, so anything else is refused.
_CODE = re.compile(r"[A-Za-z]{2,3}(_[A-Za-z0-9]{2,8})*")
_USER = re.compile(r"[\w.@+-]{1,150}")


def fetch(url: str, token: str = "", data: dict | None = None):
    """GET, or POST `data`, as JSON. The token, if any, goes only to Weblate."""
    if not url.startswith(API):
        raise ValueError("Weblate returned a link outside its API")
    headers = {"User-Agent": "shelf-language-requests"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, headers=headers,
                                     data=None if data is None else json.dumps(data).encode())
    if token:
        # An ordinary header is copied onto a redirect, whatever host it names.
        request.add_unredirected_header("Authorization", f"Token {token}")
    # Listing a translation's strings has taken a minute.
    with urllib.request.urlopen(request, timeout=120) as response:
        raw = response.read()
    return json.loads(raw) if raw else {}


def pages(url: str, get=fetch):
    for _ in range(MAX_PAGES):
        page = get(url)
        yield from page["results"]
        url = page["next"]
        if not url:
            return
    raise ValueError(f"more than {MAX_PAGES} pages from {url}")


def requested(get=fetch) -> dict[str, list[str]]:
    """Language code -> the Weblate users who asked for it, oldest first."""
    changes = list(pages(CHANGES, get))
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
- [ ] After the merge, check that {name} is listed on Weblate. The requester is then told there automatically
- [ ] Once enough is translated, add it to `SUPPORTED` and `LANGUAGE_NAMES` in `app/i18n.py`

To decline, close this issue. It is not opened again.
"""


def on_weblate(get=fetch) -> dict[str, str]:
    """Lowercased code -> the code as Weblate spells it, for every language it lists."""
    return {str(lang["code"]).lower(): str(lang["code"]) for lang in get(f"{PROJECT}languages/")}


def welcomed(code: str, get=fetch) -> bool:
    url = (f"{API}translations/shelf-library/messages/{code}/changes/"
           f"?action={COMMENT_ADDED}&page_size=100")
    return any(WELCOME in str((change.get("details") or {}).get("comment") or "")
               for change in pages(url, get))


def to_welcome(requests: dict[str, list[str]], get=fetch) -> list[str]:
    """Weblate's codes for the requested languages now open and not yet welcomed."""
    listed = on_weblate(get)
    return [listed[code.lower()] for code in requests
            if requests[code] and code.lower() in listed
            and not welcomed(listed[code.lower()], get)]


def welcome(name: str, users: list[str]) -> str:
    # Usernames passed _USER, so each mention is one Weblate account.
    return (f"{' '.join('@' + u for u in users)} Thank you for asking: {name} {WELCOME} "
            "here on Weblate. It will appear in Shelf's language picker once most of it "
            "is translated.")


def post_welcome(code: str, text: str, get=fetch) -> None:
    first = get(f"{API}translations/shelf-library/messages/{code}/units/?page_size=1")
    unit = int(first["results"][0]["id"])
    get(f"{API}units/{unit}/comments/", data={"scope": "translation", "comment": text})


def main(argv: list[str]) -> int:
    dry_run = "--dry-run" in argv
    token = os.environ.get("WEBLATE_TOKEN", "").strip()
    get = functools.partial(fetch, token=token)
    requests = requested(get)
    todo = missing(requests, existing_titles())
    named = [(code, language_name(code, get)) for code in todo]
    for code, name in named:
        title = f"{TITLE} {name} ({code})"
        if dry_run:
            print(f"would open: {title}\n\n{body(code, name, requests[code])}")
            continue
        subprocess.run(["gh", "issue", "create", "--repo", REPO, "--title", title,
                        "--body", body(code, name, requests[code])], check=True)
    print(f"{len(requests)} language(s) requested, {len(todo)} without a catalog or an issue")

    due = to_welcome(requests, get)
    if due and not token and not dry_run:
        print(f"WEBLATE_TOKEN is not set, so these requesters were not told: {', '.join(due)}")
        return 1
    for code in due:
        users = next(u for c, u in requests.items() if c.lower() == code.lower())
        text = welcome(language_name(code, get), users)
        if dry_run:
            print(f"would welcome on {code}: {text}")
            continue
        post_welcome(code, text, get)
        print(f"welcomed the requesters of {code}")
    print(f"{len(due)} requester welcome(s) due")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
