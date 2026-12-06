"""Media-typed metadata lookup, for an entry point that has a title but no barcode.

Three hand-rolled copies of "which provider answers for this media type" grew
in `app/routers/items_common.py` — the UPC dispatch, the film ladder, and the
game ladder's local `search_one_game` adapter — and photo intake was about to
become a fourth. `app/services/covers.py:211-260` already has the equivalent
seam for *cover* dispatch; this is the metadata one.

`UPC_METADATA_PROVIDERS` lives here rather than in `items_common` because a
service may not import a router: the only service-to-router import in this repo
is `cover_queue.py:208`, and it is deferred inside a function on purpose.
`items_common` re-exports the map in one line, so its own name for it still
resolves and the map is still declared exactly once. Its consumers are now both
UPC ladders **and** photo-intake confirm, which is why the comment below still
says "the UPC scan path" while the map is read from more places than that —
the comment is preserved verbatim from its original site because the reason it
records is what matters.

**Call the clients through their module objects** (`tmdb.lookup_by_title`,
`igdb.search_games`), never `from app.services.igdb import search_games`. A
from-import binds a copy at import time, and `tests/test_scan_upc_enrichment.py`
carries ~50 `monkeypatch.setattr` stubs on those two module attributes that
would silently stop landing (GOTCHAS G37).
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from app.services import covers, igdb, provider_result, title_match, tmdb, upcitemdb

logger = logging.getLogger(__name__)

# Which provider the UPC scan path asks for *metadata*, by resolved media type.
# Deliberately not covers.MEDIA_TYPE_PROVIDERS: that map's fall-through sends
# an unrecognised type to the book cover search, which is a working fallback
# for covers and a lie for metadata. Written so a future MEDIA_TYPES member
# gets the honest "no provider" answer by default rather than a film search.
UPC_METADATA_PROVIDERS: dict[str, str] = {
    "dvd": "tmdb",
    "video_game": "igdb",
}


def required_credentials(media_type: str | None) -> tuple[str, ...]:
    """Settings keys the given media type's *metadata* provider needs.

    `()` for a media type with no metadata provider (a CD, a book, anything
    absent from `UPC_METADATA_PROVIDERS`) — the same shape
    `covers.required_credentials` answers for the book default.

    The key map is read from `covers.CREDENTIAL_KEYS` rather than redeclared:
    the two maps must not be able to disagree about what "configured" means
    for a provider (GOTCHAS G49). Only the *provider* map differs between
    covers and metadata, and that difference is the comment above.
    """
    provider = UPC_METADATA_PROVIDERS.get(media_type or "")
    return covers.CREDENTIAL_KEYS.get(provider or "", ())


def game_attempts(
    queries: list[str], platform: str | None,
) -> list[tuple[str, str | None]]:
    """The `(query, platform)` pairs to try for one game, in order.

    With a platform IGDB knows (`igdb.PLATFORM_IDS`), only filtered pairs.
    There is deliberately no unfiltered fallback: the title guard compares
    titles only, so an unfiltered pass would accept another platform's
    same-named game (a Wii scan filing the DS "New Super Mario Bros."), and
    the #191 replay showed the fallback found nothing the filtered pass
    missed. With no platform, or one IGDB does not know, only unfiltered
    pairs: `igdb.search_games` silently drops the filter for an unknown
    slug. Pure — it makes no call.
    """
    if platform in igdb.PLATFORM_IDS:
        return [(q, platform) for q in queries]
    return [(q, None) for q in queries]


async def lookup_by_title(
    title: str,
    media_type: str,
    client: httpx.AsyncClient,
    *,
    platform: str | None = None,
    accept: Callable[[str], bool] | None = None,
    creds: dict[str, str | None],
) -> provider_result.ProviderResult:
    """Look one title up against the provider its media type maps to.

    `creds` is keyed by **settings key** (`tmdb_api_key`, `igdb_client_id`,
    `igdb_client_secret`) — the caller reads them with `get_setting` per key,
    never `get_all_settings`, because all three can be env-only (GOTCHAS G15).

    **This function never raises.** Not on the request, not on a parse, not on
    the `payload[0]` index, and not on a media type nobody has mapped. Every
    exit is a `ProviderResult`, so a caller needs no handler and cannot turn a
    provider hiccup into a 500. An exception from a client — which the clients
    themselves already avoid — is answered `transport_failed`.

    **`found`'s payload is always a single dict, never a list** (GOTCHAS G45).
    `tmdb.lookup_by_title` answers a dict and `igdb.search_games` answers a
    list; the unwrap happens here so no caller ever meets the asymmetry. For a
    game it is `[0]` without `accept` and the first accepted candidate with
    it. `found` carrying an *empty* list is answered `no_match` rather than
    raising `IndexError`.

    **Who guards the IGDB result** (GOTCHAS G74). Without `accept`, IGDB is
    asked with `limit=1`, so what comes back is its *first* guess at the
    title, not a record it vouches for — this helper does no title matching
    and the caller is required to guard the result. Photo intake guards it
    with `title_match.titles_match_exactly`. With `accept`, the helper asks
    for ten and returns the first candidate, in IGDB's order, whose `title`
    `accept` approves, or `no_match` when none is. The selection is then
    decided here, in the one place that sees the list. `accept` exists for
    the UPC game scan. A non-`found` result is returned as it stands and
    `accept` is not called on it. If `accept` raises, the result is
    `transport_failed`, like any other exception below. The TMDb branch
    ignores `accept`; the UPC film scan uses `film_ladder` instead.

    **Log outcomes and titles, never a URL** (GOTCHAS G76). TMDb's v3 key
    travels as `?api_key=` in the query string, and only the `httpx` logger
    carries `RedactQueryFilter` — a URL logged to this module's logger would
    print the key in full.
    """
    provider = UPC_METADATA_PROVIDERS.get(media_type or "")
    if provider is None:
        # A CD, a book, or any MEDIA_TYPES member nobody has given a metadata
        # provider: the honest answer, with no outbound call.
        return provider_result.no_match("none")

    if not all(creds.get(key) for key in covers.CREDENTIAL_KEYS.get(provider, ())):
        # Not an error, and not a request: an unconfigured provider files the
        # row title-only, exactly as it does today.
        return provider_result.no_credential(provider)

    try:
        if provider == "tmdb":
            # Payload is already a dict; pass the record through untouched.
            return await tmdb.lookup_by_title(title, creds["tmdb_api_key"], client)
        if provider == "igdb":
            result = await igdb.search_games(
                title,
                creds["igdb_client_id"],
                creds["igdb_client_secret"],
                client,
                platform=platform,
                limit=10 if accept is not None else 1,
            )
            if not result.found:
                return result
            # G45: the payload is a *list*. Unwrap it here, and treat a `found`
            # carrying nothing as the miss it is rather than an IndexError.
            if not result.payload:
                return provider_result.no_match(provider, status=result.status)
            if accept is None:
                return result.with_payload(result.payload[0])
            for candidate in result.payload:
                if accept(candidate.get("title") or ""):
                    return result.with_payload(candidate)
            return provider_result.no_match(provider, status=result.status)
    except Exception:
        logger.debug(
            "Title lookup raised for %s (%s) — reporting transport_failed",
            title, provider, exc_info=True,
        )
        return provider_result.transport_failed(provider)

    # A provider named in the map with no branch above. Unreachable today and
    # deliberately not an assertion: a half-wired provider should file the row
    # title-only, not 500 a bulk confirm.
    logger.warning("No lookup branch for metadata provider %s — filing title only", provider)
    return provider_result.no_match(provider)


# A bracketed year on the RAW barcode title ("Appleseed (2004) [DVD]").
# `clean_title` strips brackets, so this must run on the raw title.
_BRACKET_YEAR = re.compile(r"[\[(]((?:19|20)\d{2})[\])]")


@dataclass(frozen=True)
class FilmMatch:
    """What `film_ladder` decided.

    `result` is the record `enrich_status` projects from. `pick` is the one
    film to file, or None. `choices` is the films for the choice card,
    agreeing ones first. `query` is the rung that answered, or None.
    """

    result: provider_result.ProviderResult
    pick: dict | None = None
    choices: list[dict] = field(default_factory=list)
    query: str | None = None


def select_film(
    results: list[dict], whole_title: str, raw_title: str,
) -> tuple[dict | None, list[dict]]:
    """Pure. Pick the one film whose title is `whole_title`, whole (#252).

    `whole_title` is the whole cleaned title, never the rung. Exactly one
    agreeing candidate is the pick. Two or more are a pick only when
    `raw_title` carries exactly one bracketed 4-digit year and exactly one
    agreeing candidate has that `publish_year`. Choices are the agreeing
    candidates, then the rest, in TMDb's order.
    """
    agreeing = [r for r in results if title_match.film_title_agrees(r.get("title"), whole_title)]
    # A film whose whole title is the barcode's outranks one that agrees only
    # by dropping its ": subtitle" (test drive #252: "Goodfellas" also
    # matched "GoodFellas: Behind Closed Doors", a documentary).
    exact = [r for r in agreeing if title_match.film_title_equal(r.get("title"), whole_title)]
    if exact:
        agreeing = exact
    rest = [r for r in results if not any(r is a for a in agreeing)]
    choices = agreeing + rest
    pick = None
    if len(agreeing) == 1:
        pick = agreeing[0]
    elif len(agreeing) > 1:
        years = _BRACKET_YEAR.findall(upcitemdb._STARRED.sub(" ", raw_title or ""))
        if len(years) == 1:
            same = [r for r in agreeing if r.get("publish_year") == int(years[0])]
            if len(same) == 1:
                pick = same[0]
    if pick is not None:
        choices = [pick] + [r for r in choices if r is not pick]
    return pick, choices


def _year_decides(pick: dict, films: list[dict], whole_title: str, raw_title: str) -> bool:
    """Pure. True when `raw_title`'s one bracketed year singles out `pick` (C2).

    That is: the raw title carries exactly one bracketed year, `pick` has it,
    and no other film in `films` that agrees with `whole_title` has it.
    """
    years = _BRACKET_YEAR.findall(upcitemdb._STARRED.sub(" ", raw_title or ""))
    if len(years) != 1 or pick.get("publish_year") != int(years[0]):
        return False
    same = [r for r in films if r.get("publish_year") == int(years[0])
            and title_match.film_title_agrees(r.get("title"), whole_title)]
    return len(same) == 1 and same[0] is pick


def _union(first: list[dict], second: list[dict]) -> list[dict]:
    """Pure. `first`, then each film of `second` not already in it (#259, #256).

    Deduplicated by `tmdb_id`, `first`'s copy kept. A film with no `tmdb_id`
    is always kept: two id-less films are never the same film by default.
    """
    seen = {f.get("tmdb_id") for f in first if f.get("tmdb_id") is not None}
    merged = list(first)
    for film in second:
        tmdb_id = film.get("tmdb_id")
        if tmdb_id is not None:
            if tmdb_id in seen:
                continue
            seen.add(tmdb_id)
        merged.append(film)
    return merged


# A search that failed rather than missed: it stops the ladder on a rung,
# and leaves a page-1 pick unconfirmed on page 2 (#256).
_FAILED = ("rejected", "rate_limited", "transport_failed")


async def film_ladder(
    queries: list[str],
    raw_title: str,
    client: httpx.AsyncClient,
    *,
    api_key: str,
) -> FilmMatch:
    """Walk the film search ladder and decide which film, if any, to file.

    Each rung is a `tmdb.search_movies` call for the whole first page
    (`limit=None`). The ladder stops at the **first rung whose search is
    `found`**, whether or not a film agrees. `rejected`, `rate_limited` and
    `transport_failed` stop it with that record, as `items_common._first_hit`
    does. Every rung missing folds to `provider_result.combine`.

    Agreement is always against `queries[0]`, the whole cleaned title, never
    the rung that answered (#252). **The payload of `result` on a hit is the
    rung's list**, unwrapped once into `pick` / `choices` here (G45). Callers
    read `pick` and `choices`, never `result.payload`. Never raises.

    Two extra requests, each at most once per scan, each paced through
    `outbound.fetch` like the rungs:

    - **Tail union (#259).** When the rung that is `found` is the whole
      title's head (`upcitemdb.film_head_and_tail`: "Mill Creek" in
      "Mill Creek - Fight Club"), no film is picked, and the tail has not been
      sent, the tail is searched and `select_film` ranks the head's films
      then the tail's, deduplicated by `tmdb_id` (`_union`). The union is
      **choice-only**: it adds rows and never files one, not even a tail
      film equal to the whole title (G46). (A tail reached as an ordinary
      rung, every earlier rung having missed, still picks, per #252.) A tail
      search that is not a non-empty `found` leaves the head's choices.
      `result` stays the head's record.
    - **Page-2 check (#256).** When there is a pick and the rung it came from
      reported `total_pages > 1` (through `on_total_pages`; a search that
      never reports reads as one page), page 2 of that rung is searched and
      `select_film` re-runs over page 1 + page 2. A second agreeing film
      turns the pick into a choice unless the bracketed year decides. Page 2
      may confirm the pick but not replace it: a pick that is not the page-1
      pick stands only when a unique bracketed year chose it
      (`_year_decides`); otherwise no pick, with the merged choices. Page 2
      `no_match` or empty leaves the pick. Page 2 `rejected`, `rate_limited`,
      `transport_failed` or raising leaves **no pick** and the choices from
      before the request: an unconfirmed pick is a doubtful one (G46).
      `result` stays the rung's page-1 record.

    Every request sits in the same `try`/`except` → `transport_failed`.
    """
    whole_title = queries[0] if queries else ""
    head, tail = upcitemdb.film_head_and_tail(whole_title)
    sent: set[str] = set()
    total_pages: dict[str, int] = {}

    async def search(query: str, page: int = 1) -> provider_result.ProviderResult:
        kwargs: dict = {}
        if page == 1:
            sent.add(query)

            def record(n: int, query: str = query) -> None:
                total_pages[query] = n

            kwargs["on_total_pages"] = record
        else:
            kwargs["page"] = page
        try:
            return await tmdb.search_movies(query, api_key, client, limit=None, **kwargs)
        except Exception:
            # No exc_info: an httpx error can carry the URL, and a v3 key
            # rides in its query string (G76).
            logger.debug("TMDb film rung raised for %s", query)
            return provider_result.transport_failed("tmdb")

    results = []
    for query in queries:
        if query in sent:
            continue
        result = await search(query)
        if result.found and result.payload:
            films = list(result.payload)
            pick, choices = select_film(films, whole_title, raw_title)
            if pick is None and query == head and tail and tail not in sent:
                tail_result = await search(tail)
                if tail_result.found and tail_result.payload:
                    # Choice-only: the union ranks the rows and never files
                    # one, even a tail film equal to the whole title (C3).
                    _, choices = select_film(
                        _union(films, list(tail_result.payload)), whole_title, raw_title)
            if pick is not None and total_pages.get(query, 1) > 1:
                page2 = await search(query, page=2)
                if page2.outcome in _FAILED:
                    pick = None
                elif page2.found and page2.payload:
                    merged = _union(films, list(page2.payload))
                    page1_pick = pick
                    pick, choices = select_film(merged, whole_title, raw_title)
                    # Page 2 may confirm the pick, not replace it: another
                    # film stands only when a unique bracketed year chose it
                    # (C2). Otherwise both are offered.
                    if pick is not None and pick is not page1_pick and not _year_decides(
                            pick, merged, whole_title, raw_title):
                        pick = None
            return FilmMatch(result=result, pick=pick, choices=choices, query=query)
        if result.found:
            # G45: a `found` carrying nothing is the miss it is.
            result = provider_result.no_match("tmdb", status=result.status)
        results.append(result)
        if result.outcome in _FAILED:
            return FilmMatch(result=result)
    return FilmMatch(result=provider_result.combine(results, provider="ladder"))
