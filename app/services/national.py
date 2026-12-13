"""Registry of national metadata providers keyed by ISBN-13 registration-group
prefix, plus a shared MARC-language <-> ISO 639-1 mapper — a re-export of
`bib_normalize.to_iso639_1`/`MARC_TO_ISO639_1` plus the reverse direction
(`iso_to_marc`) that lives here.

Registry key format: unhyphenated digit prefixes of the ISBN-13, matching as
many leading digits of the registration group as the provider needs. For
example the German-language group "978-3" is keyed as "9783" (ISBNs are
always stored unhyphenated in this codebase, so the registry follows suit).
A future provider for a narrower 5-digit group (e.g. "978-3-86" for a
specific German sub-publisher range) can coexist with the 4-digit "9783" key
because `provider_for` resolves the *longest* matching prefix, not the first.
"""

from __future__ import annotations

from types import ModuleType

# to_iso639_1 lives in bib_normalize (format-independent, shared with the
# flat-JSON and Dublin Core providers). Re-exported here because the registry
# is what callers already reach for: intake.py, openlibrary.py, googlebooks.py.
from app import i18n
from app.i18n import N_
from app.services.bib_normalize import MARC_TO_ISO639_1, to_iso639_1  # noqa: F401

from app.services import bn, bne, bnf, dnb, kb, neodb, oszk, porbase, sbn

# ISBN-13 prefix (unhyphenated, longest-match wins) -> provider module.
#
# 97888/97912 are 5-digit keys, not 4 — app/database.py:118-127 (migration 23,
# "Backfill language from ISBN registration group") already keys these same
# two prefixes to 'it' at 5 digits, beside 5-digit 97884/97885/97887 and
# 4-digit 9783/9782. A 4-digit "9788" key here would also swallow 978-84
# (Spain), 978-85 (Brazil) and 978-80 (Czech/Slovak), routing their ISBNs to
# an Italian catalogue that answers numFound: 0 for all three.
PREFIX_PROVIDERS: dict[str, ModuleType] = {
    "9782": bnf,  # 978-2: French-language group (France, and also Belgium, Switzerland, Quebec)
    "97910": bnf,  # 979-10: France
    "9783": dnb,  # 978-3: German-language registration group
    "978615": oszk,  # 978-615: Hungary
    "978963": oszk,  # 978-963: Hungary
    "97883": bn,  # 978-83: Poland (Biblioteka Narodowa)
    "97888": sbn,  # 978-88: Italian registration group
    "97912": sbn,  # 979-12: Italian registration group (no ISBN-10 equivalent)
    "97884": bne,  # 978-84: Spain
    "97913": bne,  # 979-13: Spain (no ISBN-10 equivalent)
    "97890": kb,  # 978-90: Netherlands
    "97894": kb,  # 978-94: Netherlands
    "978972": porbase,  # 978-972: Portugal (older group)
    "978989": porbase,  # 978-989: Portugal
    "9787": neodb,  # 978-7: mainland China
    "978957": neodb,  # 978-957: Taiwan
    "978986": neodb,  # 978-986: Taiwan
    "978626": neodb,  # 978-626: Taiwan (newer group)
    "978962": neodb,  # 978-962: Hong Kong
    "978988": neodb,  # 978-988: Hong Kong
}


def provider_for(isbn13: str) -> ModuleType | None:
    """Return the national provider module for `isbn13`, using longest-prefix
    match over PREFIX_PROVIDERS. Returns None when nothing matches."""
    if not isbn13:
        return None
    best_key = None
    for key in PREFIX_PROVIDERS:
        if isbn13.startswith(key):
            if best_key is None or len(key) > len(best_key):
                best_key = key
    return PREFIX_PROVIDERS[best_key] if best_key is not None else None


# Reverse mapping, ISO 639-1 -> MARC. Where multiple MARC codes map to one
# ISO code, this keeps the FIRST one listed in MARC_TO_ISO639_1 (dict
# insertion order is preserved, and later duplicate ISO keys are skipped),
# so "de" reverses to "ger", not "deu".
_ISO_TO_MARC: dict[str, str] = {}
for _marc, _iso in MARC_TO_ISO639_1.items():
    _ISO_TO_MARC.setdefault(_iso, _marc)


def iso_to_marc(code: str | None) -> str | None:
    """Reverse of the MARC -> ISO 639-1 mapping above, returning the first
    MARC form listed for a given ISO 639-1 code. None/unmappable -> None."""
    if not code:
        return None
    return _ISO_TO_MARC.get(code.strip().lower())


# Ordered code -> English display name, for the settings search-language
# dropdown. Order is deliberate (display order in the UI).
SEARCH_LANGS: dict[str, str] = {
    "en": N_("English"),
    "de": N_("German"),
    "fr": N_("French"),
    "es": N_("Spanish"),
    "it": N_("Italian"),
    "nl": N_("Dutch"),
    "pt": N_("Portuguese"),
    "sv": N_("Swedish"),
    "da": N_("Danish"),
    "no": N_("Norwegian"),
    "pl": N_("Polish"),
    "cs": N_("Czech"),
    "ja": N_("Japanese"),
    "ru": N_("Russian"),
    "zh": N_("Chinese"),
    "ko": N_("Korean"),
}


# Every language a book can be recorded in: code -> English name. Order carries
# no meaning (book_lang_options() sorts by the translated name). Separate from
# SEARCH_LANGS, which is the ordered metadata-search dropdown.
BOOK_LANGS: dict[str, str] = {
    "en": N_("English"),
    "de": N_("German"),
    "fr": N_("French"),
    "es": N_("Spanish"),
    "it": N_("Italian"),
    "nl": N_("Dutch"),
    "pt": N_("Portuguese"),
    "sv": N_("Swedish"),
    "da": N_("Danish"),
    "no": N_("Norwegian"),
    "pl": N_("Polish"),
    "cs": N_("Czech"),
    "ja": N_("Japanese"),
    "ru": N_("Russian"),
    "zh": N_("Chinese"),
    "ko": N_("Korean"),
    "zh-Hant": N_("Chinese (Traditional)"),
    "zh-Hans": N_("Chinese (Simplified)"),
    "ca": N_("Catalan"),
    "eu": N_("Basque"),
    "gl": N_("Galician"),
    "hu": N_("Hungarian"),
    "ga": N_("Irish"),
    "oc": N_("Occitan"),
    "ar": N_("Arabic"),
    "bg": N_("Bulgarian"),
    "hr": N_("Croatian"),
    "et": N_("Estonian"),
    "fi": N_("Finnish"),
    "el": N_("Greek"),
    "he": N_("Hebrew"),
    "hi": N_("Hindi"),
    "is": N_("Icelandic"),
    "id": N_("Indonesian"),
    "la": N_("Latin"),
    "lv": N_("Latvian"),
    "lt": N_("Lithuanian"),
    "fa": N_("Persian"),
    "ro": N_("Romanian"),
    "sr": N_("Serbian"),
    "sk": N_("Slovak"),
    "sl": N_("Slovenian"),
    "tr": N_("Turkish"),
    "uk": N_("Ukrainian"),
    "vi": N_("Vietnamese"),
    "cy": N_("Welsh"),
    "gd": N_("Scottish Gaelic"),
    "eo": N_("Esperanto"),
    "th": N_("Thai"),
    "ms": N_("Malay"),
    "bn": N_("Bengali"),
    "ta": N_("Tamil"),
    "sw": N_("Swahili"),
    "af": N_("Afrikaans"),
    "mt": N_("Maltese"),
    "sq": N_("Albanian"),
    "mk": N_("Macedonian"),
    "bs": N_("Bosnian"),
    "be": N_("Belarusian"),
    "lb": N_("Luxembourgish"),
    "ur": N_("Urdu"),
}


def canonical_book_lang(code: str | None) -> str | None:
    """The BOOK_LANGS key matching `code` (stripped, case-insensitive), as
    written in the list ("zh-hant" -> "zh-Hant"), else None."""
    if not code:
        return None
    wanted = code.strip().lower()
    for key in BOOK_LANGS:
        if key.lower() == wanted:
            return key
    return None


def book_lang_key(code: str | None) -> str:
    """The one key every spelling of a language shares: "gle" and "GA" -> "ga",
    "zh-hant" -> "zh-Hant". A code with no entry (a regional tag, free text) is
    its own key, byte for byte. None and "" give ""."""
    if not code:
        return ""
    key = canonical_book_lang(code)
    if key is None and "-" not in code:
        iso = to_iso639_1(code)
        if iso in BOOK_LANGS:
            key = iso
    return code if key is None else key


def book_lang_spellings(key: str) -> tuple[str, ...]:
    """Every stored form, lowercase, that `book_lang_key` turns into `key`:
    the key, its MARC codes, and the Open Library form ("/languages/ger") of
    each. `()` for a key with no entry. The inverse of `book_lang_key`, so a
    form added to one belongs in the other."""
    if key not in BOOK_LANGS:
        return ()
    codes = [key.lower(), *(marc for marc, iso in MARC_TO_ISO639_1.items() if iso == key)]
    # book_lang_key does not read a tag with a "-" through to_iso639_1, so
    # "/languages/zh-hant" is not a spelling of "zh-Hant".
    return (*codes, *(f"/languages/{code}" for code in codes if "-" not in code))


def book_lang_name(code: str | None) -> str:
    """Translated display name for a stored language code. A code with no
    entry (a regional tag, free text) comes back unchanged."""
    key = book_lang_key(code)
    return i18n.gettext(BOOK_LANGS[key]) if key in BOOK_LANGS else key


def book_lang_options() -> list[tuple[str, str]]:
    """(code, translated name) pairs sorted by the translated name. Computed
    per call: the locale is a per-request contextvar."""
    pairs = [(code, i18n.gettext(name)) for code, name in BOOK_LANGS.items()]
    return sorted(pairs, key=lambda p: (p[1].casefold(), p[0]))
