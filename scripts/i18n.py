#!/usr/bin/env python3
"""UI catalogs: extract, merge, compile, and the check-i18n tripwire.

    python scripts/i18n.py update    # extract strings, merge into every .po;
                                     # empty book-language names are filled
                                     # from CLDR, a translator's value wins
    python scripts/i18n.py compile   # .po -> .mo; writes only the .mo files
    python scripts/i18n.py --check   # fail if a .po misses an extracted string,
                                     # a .mo is stale against its .po (advisory
                                     # on a pull-request build), a template
                                     # string has a bare %, or text a reader
                                     # sees is not marked (scripts/i18n_text.py)

Two domains: `messages` (app/ Python and templates, keywords `_`, `gettext`,
`ngettext`, `pgettext`, `N_`) and `js` (static/js, keyword `t`). The .mo files
are committed so the image needs no Babel, which makes a stale one a real
bug: the .po says Italian, the app still serves English. On a pull-request
CI build the check only reports a stale or missing .mo (the restamp job on
main recompiles it); everywhere else it fails. No .pot is kept;
extraction runs fresh every time, so there is nothing to drift.

Weblate also writes these .po files, so this writer must not rewrite a line
Weblate authored, or every `make i18n` after a Weblate PR conflicts with
Weblate's next rebase. An existing catalog's header entry is therefore written
back exactly as read (Babel drops headers it doesn't know, such as
X-Generator, and reorders the rest), the file ends without the trailing blank
line Babel adds (translate-toolkit, Weblate's PO library, writes none), and
`compile` never touches a .po: PO-Revision-Date belongs to whoever translated.

The book-language names (`BOOK_LANGS` in app/services/national.py) are the one
place `update` writes a translation: an empty msgstr for one is filled from
Babel's CLDR data. A non-empty msgstr is never touched, so a translator's
value always wins, and no fuzzy flag is added.
"""

import copy
import io
import re
import sys
from pathlib import Path

from babel import Locale
from babel.messages.catalog import Catalog
from babel.messages.extract import extract_from_dir
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po, write_po

# scripts/ is not a package, and tests load this file by path, which skips
# sys.path[0]; put the script's own directory on the path (as stamp_sw_version does).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_context import staleness_is_enforceable  # noqa: E402
from i18n_text import check_text  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LOCALES = ROOT / "app" / "locales"
# Every language with a catalog. English is the source and has none. A language
# may be listed here before app/i18n.py serves it, so translators can start.
LANGUAGES = ("de", "fr", "it", "nl", "pl", "zh_Hans")
# domain -> (directory, Babel method map relative to it, keywords)
DOMAINS = {
    "messages": ("app", [("**.py", "python"), ("templates/**.html", "jinja2")],
                 {"_": None, "gettext": None, "ngettext": (1, 2),
                  "pgettext": ((1, "c"), 2), "N_": None,
                  "NC_": ((1, "c"), 2)}),
    "js": ("static/js", [("**.js", "javascript")], {"t": None}),
}
JINJA_OPTIONS = {"templates/**.html": {"extensions": "jinja2.ext.i18n"}}

# Babel always writes these headers into the .po and .mo. POT-Creation-Date
# changes on every run and Generated-By on every Babel bump, so either would
# churn the catalogs (and their PRs) with no translation changed; gettext
# reads none of them, so they're dropped.
# ponytail: wraps Babel's private _get_mime_headers; recheck on a Babel bump.
_DROPPED_HEADERS = {"Project-Id-Version", "POT-Creation-Date", "Generated-By"}
Catalog.mime_headers = property(
    lambda self: [h for h in Catalog._get_mime_headers(self) if h[0] not in _DROPPED_HEADERS],
    Catalog._set_mime_headers,
)


def _extract(domain: str) -> Catalog:
    subdir, method_map, keywords = DOMAINS[domain]
    catalog = Catalog()
    for filename, lineno, message, comments, context in extract_from_dir(
        ROOT / subdir, method_map, JINJA_OPTIONS, keywords=keywords,
        comment_tags=("Translators:",), strip_comment_tags=True,
    ):
        catalog.add(message, None, [(f"{subdir}/{filename}", lineno)],
                    auto_comments=comments, context=context)
    return catalog


def _po_path(lang: str, domain: str) -> Path:
    return LOCALES / lang / "LC_MESSAGES" / f"{domain}.po"


def _read(path: Path) -> Catalog:
    with open(path, "rb") as f:
        return read_po(f)


def _mo_bytes(catalog: Catalog) -> bytes:
    """Compile a catalog, leaving out any plural with an empty form.

    Babel fills an empty form with the English id at min(index, 1), so a
    one-form language (zh_Hans) gets the English singular for every number:
    "2 page". With the entry absent, gettext returns the msgid or msgid_plural
    by the English rule. Any empty form drops the entry, so it never mixes two
    languages. The input catalog is not changed; `check()` reuses it.
    """
    compiled = copy.copy(catalog)
    compiled._messages = {
        key: m for key, m in catalog._messages.items()
        if not (isinstance(m.string, (tuple, list)) and not all(m.string))
    }
    buf = io.BytesIO()
    write_mo(buf, compiled)
    return buf.getvalue()


def _header_block(text: bytes) -> bytes | None:
    """The header entry as written: everything before the first blank line.

    That is the leading comments, `msgid ""` and the header `msgstr`. None if
    the text doesn't open with a header entry, so the caller falls back to
    Babel's own.
    """
    head, sep, _ = text.partition(b"\n\n")
    return head if sep and b'msgid ""' in head else None


def _po_bytes(catalog: Catalog, header: bytes | None = None) -> bytes:
    buf = io.BytesIO()
    write_po(buf, catalog, width=0, omit_header=False, ignore_obsolete=True)
    out = buf.getvalue()
    if header is not None:
        generated = _header_block(out)
        if generated is not None:
            out = header + out[len(generated):]
    if out.endswith(b"\n\n"):
        out = out[:-1]
    return out


def _write_po(path: Path, catalog: Catalog) -> None:
    header = _header_block(path.read_bytes()) if path.exists() else None
    path.write_bytes(_po_bytes(catalog, header))


def _fill_language_names(catalog: Catalog, lang: str) -> None:
    """Fill an empty msgstr of each BOOK_LANGS name from CLDR. Never overwrite.

    Matches by code and msgid (the N_() English), never by Babel's own English
    name, which differs for bn, zh_Hant and zh_Hans (G154). The import is lazy
    so `compile` and `--check` stay free of app imports; the app root comes
    from __file__ because tests repoint ROOT.
    """
    app_root = str(Path(__file__).resolve().parent.parent)
    if app_root not in sys.path:
        sys.path.append(app_root)
    from app.services.national import BOOK_LANGS

    languages = Locale.parse(lang).languages
    for code, english in BOOK_LANGS.items():
        message = catalog.get(english)  # no context
        if message is None or message.string:
            continue
        name = languages.get(code.replace("-", "_"))
        if name:
            message.string = name[:1].upper() + name[1:]
            # A blank fuzzy entry would compile to nothing: the fill makes it a real translation.
            message.flags.discard("fuzzy")


def update() -> None:
    for domain in DOMAINS:
        template = _extract(domain)
        for lang in LANGUAGES:
            path = _po_path(lang, domain)
            if path.exists():
                catalog = _read(path)
                catalog.update(template, no_fuzzy_matching=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                catalog = Catalog(locale=lang, domain=domain, project="Shelf",
                                  copyright_holder="Shelf contributors", fuzzy=False)
                catalog.update(template, no_fuzzy_matching=True)
            if domain == "messages":
                _fill_language_names(catalog, lang)
            _write_po(path, catalog)
            print(f"updated {path.relative_to(ROOT)}")


def compile_all() -> None:
    for domain in DOMAINS:
        for lang in LANGUAGES:
            path = _po_path(lang, domain)
            catalog = _read(path)
            mo = path.with_suffix(".mo")
            mo.write_bytes(_mo_bytes(catalog))
            print(f"compiled {mo.relative_to(ROOT)}")


def _bare_percent(text: str) -> bool:
    return re.search(r"%(?![(%])", text.replace("%%", "")) is not None


def check() -> int:
    problems = []
    advisories = []
    enforce_mo = staleness_is_enforceable()
    for domain in DOMAINS:
        extracted = _extract(domain)
        wanted = {(m.id, m.context) for m in extracted if m.id}
        for m in extracted:
            # Jinja's newstyle gettext always applies `msg % variables`, so a
            # bare % in a template string 500s the page; write it as %%.
            ids = m.id if isinstance(m.id, tuple) else (m.id,)
            if any(f.startswith("app/templates/") for f, _ in m.locations) and any(
                    _bare_percent(i) for i in ids):
                problems.append(f"{m.locations[0][0]}: bare % in {m.id!r}, write %%")
        for lang in LANGUAGES:
            path = _po_path(lang, domain)
            if not path.exists():
                problems.append(f"{path.relative_to(ROOT)} is missing")
                continue
            catalog = _read(path)
            have = {(m.id, m.context) for m in catalog if m.id}
            for m in catalog:
                if not any(f.startswith("app/templates/") for f, _ in m.locations):
                    continue
                ids = m.id if isinstance(m.id, tuple) else (m.id,)
                strs = [s for s in (m.string if isinstance(m.string, tuple) else (m.string,)) if s]
                names = {n for i in ids for n in re.findall(r"%\((\w+)\)", i)}
                for s in strs:
                    if _bare_percent(s) or not set(re.findall(r"%\((\w+)\)", s)) <= names:
                        problems.append(f"{path.relative_to(ROOT)}: msgstr {s!r} for {m.id!r}: "
                                        "use %% for a percent sign and only the msgid's %(name)s")
            for msgid, _ in sorted(wanted - have, key=str):
                problems.append(f"{path.relative_to(ROOT)}: not extracted: {msgid!r}")
            mo = path.with_suffix(".mo")
            if not mo.exists() or mo.read_bytes() != _mo_bytes(catalog):
                if enforce_mo:
                    problems.append(f"{mo.relative_to(ROOT)} is stale")
                else:
                    advisories.append(f"advisory: {mo.relative_to(ROOT)} is stale "
                                      "(CI recompiles it on main)")
    unmarked = check_text(ROOT)
    for p in advisories + problems + unmarked:
        print(p)
    if problems:
        print("Run `make i18n` (update + compile), translate, then `make i18n` again.")
    if problems or unmarked:
        return 1
    print("i18n catalogs OK")
    return 0


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "update":
        update()
    elif arg == "compile":
        compile_all()
    elif arg == "--check":
        sys.exit(check())
    else:
        sys.exit(__doc__)
