"""Title-agreement guard for printed-ISBN lookups.

An OCR'd ISBN can survive its own check digit (some transpositions do), and a
checksum-valid wrong ISBN that exists in a catalogue names a *different book*.
Before intake trusts a cascade result keyed on a printed ISBN, it asks this
module whether the catalogue title agrees with the title on the row.

The **behaviour matrix in design plan section 3, step 4 is the specification**
(mirrored case-for-case in `tests/test_title_match.py`); the thresholds and
rules below are implementation constants and may change freely as long as
every matrix row still holds.

Two properties are fixed by the design and must not be relaxed:

- **Fail closed.** When the helper cannot tell, it rejects. A false reject
  costs one enrichment and lands the row exactly where today's weak path
  would; a false accept inserts the wrong book.
- **Titles only.** Subtitles are not consulted as a separate field and authors
  are never compared here — author matching lives in `app.services.authors`
  (G22).

`game_title_agrees` is the **UPC game-scan** guard. It compares whole titles,
with no prefix or similarity rule: a candidate agrees only when its key equals
the barcode title's first field, or when its platform-stripped form equals the
barcode's stripped form. Its two extra rules, `&` read as "and" and the
platform/"game only" strip, are justified by the #191 sample alone, which is
why `titles_match_exactly` is left untouched.

`film_title_agrees` is the **UPC film-scan** guard (#252), on the same key. A
TMDb candidate agrees only when its key equals the barcode's whole cleaned
title, or, when that title has no ": subtitle", when the candidate's text
before its first ":" does (retail listings drop subtitles). Never the shorter
ladder rung that found it: "The Matrix" is a rung of "The Matrix Reloaded".
"""

import difflib
import re
import unicodedata

from app.services import upcitemdb

# A trailing "(...)" or a ": subtitle" tail — series/edition decoration that
# one side may carry and the other may not.
_PARENTHETICAL = re.compile(r"\s*\([^)]*\)\s*$")
_SUBTITLE = re.compile(r"^(.*?):\s.*$")

# The alternative-title tail: "The Hobbit, or There and Back Again",
# "Moby-Dick; or, The Whale". Back covers print the long form and catalogues
# store the short one, so without this a correctly-read printed ISBN is
# rejected purely because the cover omitted the colon _SUBTITLE wants.
# The tail must be **two or more words** so that ordinary titles built around
# the word "or" ("Do or Die", "Now or Never") keep their whole selves.
_ALT_TITLE = re.compile(r"^(.+?)[,;]?\s+or,?\s+(?:\S+\s+)+\S+$", re.IGNORECASE)

# Absorbs a one-character OCR slip. Well above the same-series pairs the
# matrix requires rejected (Frog and Toad ~0.70, Dune/Dune Messiah 0.50).
SIMILARITY = 0.90


def _strip_decoration(title: str) -> str:
    """Drop one trailing parenthetical, ': subtitle', or ' or ...' tail."""
    stripped = _PARENTHETICAL.sub("", title)
    if stripped != title:
        return stripped
    match = _SUBTITLE.match(title) or _ALT_TITLE.match(title)
    return match.group(1) if match else title


def _normalize(title: str) -> str:
    """Casefold, drop everything outside [a-z0-9 ], collapse whitespace.

    Punctuation vanishes, so "Philosophers" == "Philosopher's" and curly
    quotes are equivalent to straight ones; double and trailing spaces
    collapse. CJK titles normalize to the empty string, which the caller
    treats as "cannot tell" and rejects.
    """
    return " ".join(re.sub(r"[^a-z0-9 ]", "", title.casefold()).split())


def _numeric_tokens(normalized: str) -> set[str]:
    return {tok for tok in normalized.split() if tok.isdigit()}


def titles_agree(row_title: str, catalog_title: str | None) -> bool:
    """True when the catalogue title plausibly names the book on the row.

    Decoration is ignored only when **exactly one** side carries it: two
    decorated titles are compared whole, because two titles that agree only
    on a shared prefix are two books in one series and must reject.
    """
    try:
        if not isinstance(row_title, str) or not isinstance(catalog_title, str):
            return False

        row, catalog = row_title, catalog_title
        row_bare, catalog_bare = _strip_decoration(row), _strip_decoration(catalog)
        row_decorated = row_bare != row
        catalog_decorated = catalog_bare != catalog
        if row_decorated != catalog_decorated:
            row, catalog = row_bare, catalog_bare

        a, b = _normalize(row), _normalize(catalog)
        if not a or not b:
            return False
        if a == b:
            return True

        a_nums, b_nums = _numeric_tokens(a), _numeric_tokens(b)
        if a_nums and b_nums and a_nums != b_nums:
            return False

        return difflib.SequenceMatcher(None, a, b).ratio() >= SIMILARITY
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False


# Roman numerals up to xii, mapped to their arabic form so "Modern Warfare II"
# and "Modern Warfare 2" normalize identically. Whole-token only.
_ROMAN = {
    "i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6",
    "vii": "7", "viii": "8", "ix": "9", "x": "10", "xi": "11", "xii": "12",
}


def _fold(s: str) -> str:
    """Drop combining diacritics (NFKD decompose, then strip combiners)."""
    return "".join(
        c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)
    )


_LEADING_ARTICLES = frozenset({"the", "a", "an"})


def fold_title(title: str) -> str:
    """The duplicate finder's title key: folded, with one leading article dropped.

    The composition `titles_match_exactly` uses — diacritics stripped, then
    casefolded with punctuation gone — so "Café" and "Cafe" fold alike. One
    leading "the"/"a"/"an" is dropped only when another token follows, the
    shape imports produce ("The Hobbit" vs "Hobbit"); "The" alone stays.

    An empty result means "cannot tell" and must never group: every CJK title
    folds to "", so grouping on it would make one duplicate of them all.
    """
    tokens = _normalize(_fold(title)).split()
    if len(tokens) > 1 and tokens[0] in _LEADING_ARTICLES:
        tokens = tokens[1:]
    return " ".join(tokens)


def titles_match_exactly(row_title: str, catalog_title: str | None) -> bool:
    """True when the catalogue title is the row title, exactly, after folding.

    This is the **retail** guard for the TMDb/IGDB lookups intake runs on
    rows typed as DVD or Video Game — it is variant E' from the design's
    probe, measured against 31 retail pairs. It deliberately does **not**
    call `_strip_decoration`: every relaxation that keeps that strip also
    keeps the two false accepts the guard exists to prevent — 'Dune' reads
    as a match for *Dune: Part Two* once decoration is stripped (raw ratio
    0.47), and 'ALIEN' matches *Aliens* at 0.91, over threshold. Both must
    stay rejected, so this compares titles whole: casefolded, punctuation
    and diacritics dropped, and roman numerals mapped to arabic, but with
    no notion of a "bare" title underneath the decorated one.

    `titles_agree` above is the **book** guard and is deliberately left
    untouched — it still strips decoration, because a printed-ISBN lookup's
    failure mode (a false reject) is cheaper than intake's (a wrong film
    accepted into a bulk-confirmed batch with no per-row card to catch it).
    """
    try:
        if not isinstance(row_title, str) or not isinstance(catalog_title, str):
            return False

        def norm(title: str) -> str:
            normalized = _normalize(_fold(title))
            return " ".join(_ROMAN.get(tok, tok) for tok in normalized.split())

        a, b = norm(row_title), norm(catalog_title)
        return bool(a) and bool(b) and a == b
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False


def _game_key(title: str) -> str:
    """`titles_match_exactly`'s key with `&` read as " and " first."""
    normalized = _normalize(_fold(title.replace("&", " and ")))
    return " ".join(_ROMAN.get(tok, tok) for tok in normalized.split())


def game_title_agrees(candidate: str, f1: str, stripped: str | None) -> bool:
    """True when an IGDB candidate's title is the barcode's title, whole.

    Agrees when `candidate` keys equal to `f1`, or when `stripped` is given
    and `candidate` with its platform words stripped
    (`upcitemdb.strip_game_words`) keys equal to `stripped`. An empty key on
    either side never agrees, so a candidate that strips to nothing ("Wii")
    cannot match an empty `stripped`, and an empty `f1` refuses outright. Non-str input is a refusal.

    Note the strip path also admits "New Super Mario Bros." for a barcode
    titled "New Super Mario Bros"; keeping a Wii scan off that title needs a
    platform filter outside this function (`title_lookup.game_attempts`,
    which never falls back to an unfiltered search); this one compares
    titles only.
    """
    try:
        if not isinstance(candidate, str) or not isinstance(f1, str):
            return False
        if stripped is not None and not isinstance(stripped, str):
            return False

        cand = _game_key(candidate)
        if not cand:
            return False
        want = _game_key(f1)
        if not want:
            return False
        if cand == want:
            return True
        if stripped:
            want_stripped = _game_key(stripped)
            cand_stripped = _game_key(upcitemdb.strip_game_words(candidate))
            return bool(want_stripped) and bool(cand_stripped) and cand_stripped == want_stripped
        return False
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False


def _film_key(title: str) -> str:
    """`_game_key`, with a lone "s" joined onto the word before it.

    Retail listings often write a dropped apostrophe as a space ("Big Momma s
    House"); TMDb's "Big Momma's House" keys to "big mommas house". Films only:
    the game and ISBN guards keep their own keys.
    """
    out: list[str] = []
    for tok in _game_key(title).split():
        if tok == "s" and out:
            out[-1] += "s"
        else:
            out.append(tok)
    return " ".join(out)


def film_title_equal(candidate: str, query: str) -> bool:
    """`film_title_agrees` without the subtitle allowance: the keys are equal.

    `select_film` prefers these, so a bare "Goodfellas" files *GoodFellas*
    rather than tying with *GoodFellas: Behind Closed Doors*. Fails closed.
    """
    try:
        if not isinstance(candidate, str) or not isinstance(query, str):
            return False
        want = _film_key(query)
        return bool(want) and _film_key(candidate) == want
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False


def film_title_agrees(candidate: str, query: str) -> bool:
    """True when a TMDb film's title is the barcode's whole cleaned title (#252).

    `query` is always the **whole** cleaned title (`queries[0]`), never the
    shortened rung that happened to answer: a short rung that equals another
    film's whole title ("Tom & Jerry", "The Matrix") must not file it.

    Agrees when the two keys (`_game_key`: fold, `&` as "and", roman
    numerals) are equal. When `query` has no ":", the candidate's part before
    its first ":" may also equal it, so a bare "Star Wars" reaches "Star Wars:
    A New Hope". Equality, not a similarity score, on purpose: a threshold
    that admits "Aliens" for "Alien" scores both above any usable cutoff.
    Fails closed: an empty key or non-str input is a refusal.
    """
    try:
        if not isinstance(candidate, str) or not isinstance(query, str):
            return False
        want = _film_key(query)
        if not want:
            return False
        if _film_key(candidate) == want:
            return True
        if ":" not in query and ":" in candidate:
            return _film_key(candidate.split(":", 1)[0]) == want
        return False
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False
