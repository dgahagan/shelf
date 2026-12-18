#!/usr/bin/env python3
"""Write TRANSLATORS.md: who translated Shelf, by language, from git history.

    python scripts/translators.py                     # this checkout's history
    python scripts/translators.py --history DIR       # another clone's history

A commit counts for a language when it adds translated text that its parent
did not have: a non-empty, non-fuzzy msgstr found in none of the parent's
catalogs, of any language. So a code change that only adds untranslated strings to every catalog
credits no one, nor does one that rewords a source string and carries its
translation across, nor one that renames a catalog, nor a book-language name that `make i18n` fills from CLDR. Merge commits,
bots and NOT_CREDITED are skipped. Names are the commit author's name, read
through the history's .mailmap; an author name holding "@" is left out, so no
address is ever printed.

The history must be complete, so a shallow clone is refused. Run by `make
translators` at release time (docs/development.md, Weblate).
"""

import argparse
import io
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from babel import Locale
from babel.messages.pofile import read_po

ROOT = Path(__file__).resolve().parent.parent
LOCALES = "app/locales"
DOMAINS = ("messages", "js")
WEBLATE = "https://hosted.weblate.org/engage/shelf-library/"
# The maintainer: drafts and fixes are not translation credit.
NOT_CREDITED = {"Dan Gahagan"}
BOTS = {"weblate", "hosted weblate"}


def git(history: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(history), *args], check=True,
                          capture_output=True, text=True).stdout


def credited(name: str) -> bool:
    return (bool(name.strip()) and "@" not in name and name not in NOT_CREDITED
            and not name.endswith("[bot]") and name.lower() not in BOTS)


def translations(history: Path, rev: str, path: str, skip: set[str]) -> set[tuple]:
    """The translated texts (msgstr, plural forms as one) in `path` at `rev`."""
    try:
        text = git(history, "show", f"{rev}:{path}")
    except subprocess.CalledProcessError:
        return set()
    return texts(text, skip)


def texts(text: str, skip: set[str]) -> set[tuple]:
    pairs = set()
    for message in read_po(io.StringIO(text)):
        if not message.id or message.fuzzy:
            continue
        strings = message.string if isinstance(message.string, tuple) else (message.string,)
        if all(strings) and message.id not in skip:
            pairs.add(strings)
    return pairs


def book_language_names() -> set[str]:
    """The msgids `make i18n` fills from CLDR (scripts/i18n.py)."""
    if str(ROOT) not in sys.path:
        sys.path.append(str(ROOT))
    from app.services.national import BOOK_LANGS

    return set(BOOK_LANGS.values())


def every_translation(history: Path, rev: str, skip: set[str]) -> set[tuple]:
    """Every translated text in every catalog at `rev`, whatever the language."""
    files = git(history, "ls-tree", "-r", "--name-only", rev, "--", LOCALES).split()
    return set().union(*(translations(history, rev, f, skip) for f in files if f.endswith(".po")))


def translators(history: Path, languages: list[str], skip: set[str]) -> dict[str, list[str]]:
    """Language code -> its translators, in order of first contribution."""
    found: dict[str, list[str]] = defaultdict(list)
    before: dict[str, set[tuple]] = {}
    for lang in languages:
        paths = [f"{LOCALES}/{lang}/LC_MESSAGES/{d}.po" for d in DOMAINS]
        log = git(history, "log", "--reverse", "--no-merges", "--format=%H%x09%P%x09%aN",
                  "--", *paths)
        for line in log.splitlines():
            rev, parents, name = line.split("\t", 2)
            if not credited(name) or name in found[lang]:
                continue
            parent = parents.split()[0] if parents else None
            if parent and parent not in before:
                before[parent] = every_translation(history, parent, skip)
            for path in paths:
                if translations(history, rev, path, skip) - before.get(parent, set()):
                    found[lang].append(name)
                    break
    return {lang: names for lang, names in found.items() if names}


def title(code: str) -> str:
    locale = Locale.parse(code)
    native = locale.get_display_name(code) or code
    native = native[:1].upper() + native[1:]
    english = locale.english_name or code
    return native if native == english else f"{native} · {english}"


def render(found: dict[str, list[str]], languages: list[str]) -> str:
    out = ["# Translators", "",
           "Shelf's interface is translated by volunteers, most of them on",
           f"[Weblate]({WEBLATE}). Thank you.", "",
           "This list is written from the git history by `make translators`: everyone",
           "whose commit added a translation is named under that language, as their",
           "commits name them. To change how you are listed, open an issue.", ""]
    for code in sorted(languages, key=title):
        out += [f"## {title(code)}", ""]
        names = found.get(code) or []
        out += [f"- {name}" for name in names] or [f"No one yet. [Help translate]({WEBLATE})"]
        out.append("")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--history", type=Path, default=ROOT,
                        help="a full clone of dgahagan/shelf (default: this checkout)")
    args = parser.parse_args(argv)
    if git(args.history, "rev-parse", "--is-shallow-repository").strip() == "true":
        print(f"{args.history} is a shallow clone: run `git fetch --unshallow` there first")
        return 1
    languages = sorted(p.name for p in (ROOT / LOCALES).iterdir() if p.is_dir())
    found = translators(args.history, languages, book_language_names())
    (ROOT / "TRANSLATORS.md").write_text(render(found, languages))
    print(f"wrote TRANSLATORS.md: {sum(map(len, found.values()))} credit(s) "
          f"in {len(languages)} languages")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
