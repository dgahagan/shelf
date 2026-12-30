"""UPC Item DB client — barcode → retail product, plus retail-title normalisation.

This is the one place the UPC Item DB endpoint lives. It used to have two
independent copies: one buried in the TMDb client (a UPC product lookup has no
business living there) and one raw, unpaced `client.get` in the scan router,
which ignored the `api.upcitemdb.com: 1.0` interval `app/config.py` declares.

Retail titles are not search queries. Four live lookups produced:

    Alice Madness Returns (PC DVD)
    Tom & Jerry: Lost Dragon / Giant Adventure [DVD]
    Super Mario: Odyssey - Nintendo Switch
    Goodfellas [DVD]  Feature Thriller Drama  Action  Suspense  Drama …

Stripping the bracketed tag is not enough — the last row keeps nine appended
retail category keywords that no bracket-or-suffix rule removes. So `clean_title`
strips, and `search_queries` is willing to *shorten*: a ladder of progressively
shorter leading fragments, tried in order until a provider answers. The film
path (TMDb) climbs that ladder. The game path (IGDB) does not: it sends
`game_queries`, at most two queries built from the title's first field, with no
shortening rungs.

`clean_title`, `search_queries`, `strip_game_words`, `game_title_fields` and
`game_queries` are pure — no I/O, so they test offline.
"""

import logging
import re

import httpx

import app.config
from app.services import outbound, provider_result

logger = logging.getLogger(__name__)

# Platform / format tokens that appear as a trailing " - <token>" suffix.
_PLATFORM_SUFFIXES = [
    "Nintendo Switch", "Switch",
    "PlayStation 5", "PlayStation 4", "PlayStation 3",
    "PS5", "PS4", "PS3",
    "Xbox Series X", "Xbox One", "Xbox 360",
    "Wii U", "Wii",
    "3DS", "PC",
    "Blu-ray", "DVD", "4K", "UHD",
]

# Retail noise that can appear anywhere in the title, as whole words.
_NOISE_PHRASES = [
    "Special Edition", "Collector's Edition", "Anniversary Edition",
    "Combo Pack", "Digital Copy", "Steelbook",
    "Widescreen", "Fullscreen",
    # Seller condition text. Never bare "New": it would eat New Moon.
    "Brand New", "Still Sealed", "Factory Sealed", "Sealed",
    "Blu-ray", "Bluray", "DVD", "4K", "UHD",
]

# Seller emphasis such as "**BRAND NEW**": the asterisks and what they wrap.
# Issue #252's probe title carried "Appleseed [import Allemand] Sealed".
_STARRED = re.compile(r"\*\*[^*]*\*\*")
_BRACKETED = re.compile(r"[\[(][^\])]*[\])]")
_TRAILING_PLATFORM = re.compile(
    r"\s+[-–]\s*(?:" + "|".join(re.escape(p) for p in _PLATFORM_SUFFIXES) + r")\s*$",
    re.IGNORECASE,
)
_NOISE = re.compile(
    r"(?<!\w)(?:" + "|".join(re.escape(n) for n in _NOISE_PHRASES) + r")(?!\w)",
    re.IGNORECASE,
)
_SEGMENT_BREAK = re.compile(r":|\s+-\s+|\s+–\s+|\s+/\s+")
# A dash only: ':' and ' / ' separate a subtitle or a second title, not a
# publisher, so the film-only tail rung does not split on them.
_TAIL_BREAK = re.compile(r"\s+[-–]\s+")

_LEADING_ARTICLES = {"the", "a", "an"}

# Shortest a *shortened* rung may be. A one-word provider search does not fail,
# it matches a different work — "Tom" and "Super" both return a confident wrong
# answer that the scan tail files as fact. Below the floor the ladder simply
# stops, and the item is filed title-only, which is what happened before the
# ladder existed. Missing enrichment is recoverable; wrong enrichment is not.
MIN_SOLO_WORD = 7

# Trailing joiners a shortened fragment can end on ("Tom & Jerry:" from a
# three-word cut of "Tom & Jerry: Lost Dragon"). Every rung is tidied, not just
# the first — otherwise the ladder sends a query with dangling punctuation and
# a near-duplicate rung survives deduplication. Brackets are here because
# `_BRACKETED` stops at the first closer, so a nested tag such as
# "Movie (Director's Cut [Special])" leaves its outer partner behind.
_EDGE_PUNCT = " -–:/,;.&()[]"


def clean_title(raw: str) -> str:
    """Strip retail format tags, platform suffixes and edition noise from a title.

    Matching is case-insensitive; surviving words keep their original case.
    Returns "" when nothing is left (a format-only title such as "[DVD]").
    """
    if not raw:
        return ""
    text = _BRACKETED.sub(" ", raw)
    # Applied repeatedly: "Zelda - Switch - DVD" sheds one suffix per pass.
    while True:
        stripped = _TRAILING_PLATFORM.sub("", text)
        if stripped == text:
            break
        text = stripped
    text = _STARRED.sub(" ", text)
    text = _NOISE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text.strip(_EDGE_PUNCT)


def search_queries(raw: str) -> list[str]:
    """A ladder of progressively shorter queries for one retail title.

    Rung 1 is the cleaned title; rung 2 its leading segment before the first
    ':', ' - ', ' – ' or ' / '; rung 3 its first three words; rung 4 its first
    word (its first two when that word is an article), and only when that is
    at least `MIN_SOLO_WORD` characters. Deduplicated in order, empties dropped
    — so at most four requests per provider, and an empty or format-only title
    yields [] rather than a query nobody should send.
    """
    base = clean_title(raw)
    if not base:
        return []

    rungs = [base, _SEGMENT_BREAK.split(base)[0]]

    words = base.split()
    if len(words) > 3:
        rungs.append(" ".join(words[:3]))
    if words:
        take = 2 if words[0].lower() in _LEADING_ARTICLES and len(words) > 1 else 1
        head = " ".join(words[:take])
        # `head == base` is the whole title, not a shortening, so the floor
        # does not apply to it — it dedupes away a moment later anyway.
        if head == base or len(head) >= MIN_SOLO_WORD:
            rungs.append(head)

    seen: set[str] = set()
    ladder = []
    for rung in rungs:
        rung = rung.strip(_EDGE_PUNCT)
        if rung and rung not in seen:
            seen.add(rung)
            ladder.append(rung)
    return ladder


# A retail game title carries its fields separated by two-plus spaces or " | ":
# "Call of Duty: Black Ops III  Activision  PlayStation 4  047875874589".
_FIELD_BREAK = re.compile(r"\s{2,}|\s\|\s")


def film_head_and_tail(base: str) -> tuple[str, str | None]:
    """Split a **cleaned** film title at its first spaced dash into `(head, tail)`.

    `head` is the text before the dash (the publisher in a publisher prefix),
    `tail` the text after it, or `None` when there is no spaced ' - ' / ' – '
    or either side is empty. Film-only: games and music share `search_queries`
    and do not use the tail. #259: in "Mill Creek - Fight Club" the head is
    "Mill Creek" and the tail "Fight Club", the film.
    """
    parts = _TAIL_BREAK.split(base or "", maxsplit=1)
    if len(parts) < 2:
        return base or "", None
    head, tail = parts[0].strip(_EDGE_PUNCT), parts[1].strip(_EDGE_PUNCT)
    return head, (tail or None) if head else None


def film_queries(raw: str) -> list[str]:
    """`search_queries` over a retail film title's **first field** only, plus a tail rung.

    Listings append genre words after a double space ("Goodfellas [DVD]  Feature
    Thriller Drama  Action"); the film's whole-title agreement (#252) must
    judge the title, not the genre list. The same split #191's
    `game_title_fields` makes for games.

    When the title has a spaced dash, the segment after it is appended as a
    last rung (#259: "Mill Creek - Fight Club" -> ... , "Fight Club"), unless
    it is already in the ladder. It is a search rung only: the agreement target
    stays `queries[0]` (G46). `title_lookup.film_ladder` is what makes the rung
    useful, by searching it when the head's films do not agree.
    """
    first_field = _FIELD_BREAK.split((raw or "").strip())[0]
    ladder = search_queries(first_field)
    base = clean_title(first_field)
    _, tail = film_head_and_tail(base)
    if tail and tail not in ladder:
        ladder.append(tail)
    return ladder


_NUMBER_WORDS = (
    "one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen twenty"
).split()
_ORDINAL_WORDS = (
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh "
    "twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth "
    "nineteenth twentieth"
).split()
_SEASON_MARKER = re.compile(
    r"(?<!\w)(?:the\s+)?(?:complete\s+)?(?:"
    r"(?:season|series)\s+(?P<num>\d+|" + "|".join(_NUMBER_WORDS) + r")"
    r"|(?P<ord>\d+(?:st|nd|rd|th)|" + "|".join(_ORDINAL_WORDS) + r")\s+season"
    r")\s*$"
    r"|(?<!\w)(?:the\s+)?(?P<all>complete\s+series)\s*$",
    re.IGNORECASE,
)
_TITLE_TRAILER = re.compile(r"(?:\s+|^)(?:the|complete)\s*$", re.IGNORECASE)


def season_marker(cleaned: str) -> tuple[str, int | None, bool] | None:
    """Find an end-of-title season marker in a **cleaned** film title.

    Returns `(series_title, season_number, complete)`: `("GitS: SAC", 1, False)`
    for "GitS: SAC - Season 1", `("Firefly", None, True)` for "Firefly: The
    Complete Series", `None` when there is no marker, when it is not at the end
    ("Season of the Witch"), or when no series title is left ("Season 1" is no
    title to search, G46).
    """
    text = (cleaned or "").strip()
    match = _SEASON_MARKER.search(text)
    if not match:
        return None
    head = text[: match.start()].strip(_EDGE_PUNCT)
    while True:
        trimmed = _TITLE_TRAILER.sub("", head).strip(_EDGE_PUNCT)
        if trimmed == head:
            break
        head = trimmed
    if not head:
        return None
    if match.group("all"):
        return head, None, True
    raw = (match.group("num") or match.group("ord")).lower()
    if raw.isdigit():
        number = int(raw)
    elif raw[0].isdigit():
        number = int(raw[:-2])
    elif raw in _NUMBER_WORDS:
        number = _NUMBER_WORDS.index(raw) + 1
    else:
        number = _ORDINAL_WORDS.index(raw) + 1
    return head, number, False


# Console names, anywhere in a title. Ported verbatim from the probe's PLAT.
_GAME_PLATFORM_WORDS = re.compile(
    r"(?<!\w)(?:nintendo\s*(?:switch|wii u|wii|3ds|ds)?|playstation\s*\d?|ps\s?[1-5]"
    r"|xbox\s*(?:360|one|series [xs])?|wii u|wii|3ds|switch|pc)(?!\w)",
    re.IGNORECASE,
)
# "Game only" tags, a trailing "for" (left by "Revita for Playstation 4"), and
# bare barcodes of eight or more digits.
_GAME_WORDS = re.compile(r"(?i)\b(video )?game( only)?\b|\bfor\b\s*$|\b\d{8,}\b")


def strip_game_words(text: str) -> str:
    """Remove platform names, "game only" tags, a trailing "for" and long digit runs.

    Takes no brand. Whitespace is collapsed and edge punctuation trimmed.
    """
    text = _GAME_PLATFORM_WORDS.sub(" ", text or "")
    text = _GAME_WORDS.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(_EDGE_PUNCT)


def game_title_fields(raw: str, brand: str | None) -> tuple[str, str]:
    """Split a retail game title into `(f1, stripped)`.

    `f1` is the first field (split before `clean_title` collapses the
    whitespace that marks the fields), cleaned. `stripped` is `f1` without a
    leading `brand` (only when `f1` is longer than the brand by more than two
    characters) and without `strip_game_words` noise. Empty, whitespace-only
    and format-only input gives `("", "")`.
    """
    f1 = clean_title(_FIELD_BREAK.split((raw or "").strip())[0])
    if not f1:
        return "", ""
    text = f1
    brand = (brand or "").strip()
    if brand and text.lower().startswith(brand.lower()) and len(text) > len(brand) + 2:
        text = text[len(brand):]
    return f1, strip_game_words(text)


def game_queries(raw: str, brand: str | None) -> list[str]:
    """The IGDB queries for a retail game title: `[f1, stripped]`.

    Deduplicated in order, empties dropped, so at most two. There are no
    shortening rungs. When the list is not empty, `[0] == f1` — `stripped`
    derives from `f1` — and `_scan_upc_game` in `items_common.py` files
    `queries[0]` when IGDB has no match.
    """
    f1, stripped = game_title_fields(raw, brand)
    return list(dict.fromkeys(q for q in (f1, stripped) if q))


async def lookup(upc: str, client: httpx.AsyncClient) -> provider_result.ProviderResult:
    """Look up a barcode, returning a `ProviderResult` (`provider="upcitemdb"`).

    `found`'s payload is `{"title", "category", "brand", "images"}` — the
    whole useful part of the response, not just the title.

    `no_match` for every failure that means "no such record": a non-200 that is
    not a 5xx, a malformed body, an empty `items` list. That is the contract the bare catch
    existed for — an unresolvable UPC must reach the scan page's "not found"
    manual-add form rather than an error.

    **A transport failure is not one of those.** Every `httpx.HTTPError` (no
    connection, a timeout, a connection closed without an answer) is recorded
    as `transport_failed` rather than folded
    into `no_match`, so `_scan_upc` can render the connectivity card and log
    the scan as `error`. Offline is not "no such record" (GOTCHAS G47).

    a 5xx is `transport_failed` carrying its status.

    `rate_limited` for a 429 — a rate-limited product lookup is not "unknown
    barcode" either.
    """
    try:
        resp = await outbound.fetch(
            client, "GET", app.config.upc_lookup_url(), params={"upc": upc}, timeout=10,
        )
        classified = provider_result.classify_response("upcitemdb", resp)
        if classified is not None:
            logger.debug("UPC Item DB lookup failed: HTTP %d", resp.status_code)
            return classified
        items = resp.json().get("items", [])
        if not items:
            return provider_result.no_match("upcitemdb", status=resp.status_code)
        item = items[0]
        return provider_result.found("upcitemdb", {
            "title": item.get("title"),
            "category": item.get("category"),
            "brand": item.get("brand"),
            "images": item.get("images") or [],
        }, status=resp.status_code)
    except httpx.HTTPError:
        # Offline is not "no such record". `_scan_upc` renders the
        # connectivity card and logs the scan as `error` off this outcome;
        # telling a self-hoster with broken DNS that the disc was not found
        # sends them looking for the wrong thing, and makes the scan log
        # agree with the wrong story. GOTCHAS G47.
        return provider_result.transport_failed("upcitemdb")
    except Exception:
        logger.debug("UPC Item DB lookup error", exc_info=True)
        return provider_result.no_match("upcitemdb")
