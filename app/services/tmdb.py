"""TMDb API client for movie/TV metadata lookup."""

import re
from collections.abc import Callable

import httpx

from app import config, i18n
from app.services import outbound, provider_result, sendable

TMDB_SEARCH_URL = f"{config.TMDB_URL_DEFAULT}/search/movie"
TMDB_IMAGE_ROOT = "https://image.tmdb.org/t/p"
# Kept as its own constant — app/services/covers.py's cover-allowlist comment
# names it by this name, and callers that only ever wanted the default poster
# size still read more plainly as TMDB_IMAGE_BASE than as image_url(..., "w500").
TMDB_IMAGE_BASE = f"{TMDB_IMAGE_ROOT}/w500"

# A v3 "API Key" is 32 hex characters; a v4 "API Read Access Token" is a JWT.
_V3_KEY = re.compile(r"[0-9a-fA-F]{32}")

# What TMDb answers with when it will not accept the credential. Named once so
# the Settings key test and the real lookup cannot disagree about what counts
# as a rejection — they already share `_auth`, and this is the other half of
# the same "one decision in one place" argument. 403 is a suspended key.
_AUTH_STATUSES = (401, 403)


def _auth(api_key: str) -> tuple[dict, dict]:
    """Request kwargs for either TMDb credential type: (extra_params, headers).

    v3 "API Key" (32 hex characters) authenticates as `?api_key=`; v4 "API Read
    Access Token" authenticates as a Bearer header. Returned as a pair rather
    than one merged dict so the auth parameter can never shadow `query`, and so
    a test can assert each half independently.

    Every TMDb request in this module builds itself through here — the auth bug
    this replaces was a one-line difference between two call sites.
    """
    if api_key and _V3_KEY.fullmatch(api_key):
        return {"api_key": api_key}, {}
    return {}, {"Authorization": f"Bearer {api_key}"}


def _refused(
    classified: provider_result.ProviderResult, *, miss_statuses: tuple[int, ...] = (),
) -> provider_result.ProviderResult:
    """Turn a refused query into "TMDb could not answer", keep a true miss a miss.

    `provider_result.classify_response` maps any non-200, non-5xx, non-auth,
    non-429 status (400, 404, 422, ...) to `no_match`. For a search endpoint
    that is wrong: a search has no "no such record" 404, so a refused query
    means TMDb did not answer, and filing the title bare as "no such film"
    would hide that. Such a `no_match` becomes `transport_failed` carrying the
    status (`scan_outcome.enrich_status` reads it as "unavailable").
    `miss_statuses` names the statuses that really are a miss: `movie_details`
    passes `(404,)`, because a deleted TMDb id is "no such film".

    `classify_response` stays shared and untouched: other providers' 404 on a
    by-id lookup is a genuine miss. Every other outcome passes through as is.
    """
    if classified.outcome == "no_match" and classified.status not in miss_statuses:
        return provider_result.transport_failed("tmdb", status=classified.status)
    return classified


def _search_url() -> str:
    """The search endpoint under the current base URL (read at call time)."""
    return f"{config.tmdb_url()}/search/movie"


def _tv_search_url() -> str:
    """The TV search endpoint under the current base URL (read at call time)."""
    return f"{config.tmdb_url()}/search/tv"


def image_url(file_path: str, size: str = "w500") -> str:
    """Build a full TMDb image URL from a `file_path` (e.g. `/abc.jpg`) and a
    size token (e.g. `w500`, `original`). `file_path` carries TMDb's leading
    slash, so this is a plain join of root, size, and path."""
    return f"{TMDB_IMAGE_ROOT}/{size}{file_path}"


async def lookup_by_title(
    title: str, api_key: str, client: httpx.AsyncClient,
) -> provider_result.ProviderResult:
    """Search TMDb by title, returning a `ProviderResult` (`provider="tmdb"`).

    `found`'s payload is today's metadata dict. `rejected` for 401/403
    (`_AUTH_STATUSES`) — distinct from "no such film", which is `no_match`;
    without that distinction an auth failure used to be filed as a bare
    title. `rate_limited` for a 429, checked after the auth-status
    classification so a rejected key still wins over a quota signal on the
    same response (`provider_result.classify_response`'s own ordering).
    `transport_failed` for a dead socket or any other exception raised by the
    request itself, and — carrying the status — for a 5xx, any other refused
    query (a 400, 404 or 422: a search has no "no such record" 404, see
    `_refused`) and a 200 whose body cannot be read. `no_match` only for a 200
    with an empty result set. Only the request and the parse sit inside their
    own catch-all handlers, so the auth/rate-limit signal cannot be eaten.
    """
    extra_params, headers = _auth(api_key)
    try:
        resp = await outbound.fetch(
            client, "GET",
            _search_url(),
            params={"query": title, **extra_params},
            headers=headers,
            timeout=10,
        )
    except Exception:
        return provider_result.transport_failed("tmdb")

    classified = provider_result.classify_response("tmdb", resp, auth_statuses=_AUTH_STATUSES)
    if classified is not None:
        return _refused(classified)

    try:
        results = resp.json()["results"]
        if not isinstance(results, list):
            raise ValueError("tmdb results is not a list")
        if not results:
            return provider_result.no_match("tmdb", status=resp.status_code)
        movie = results[0]
        cover_url = image_url(movie["poster_path"]) if movie.get("poster_path") else None
        year = (movie.get("release_date") or "")[:4]
        return provider_result.found("tmdb", {
            "title": movie.get("title", ""),
            "description": movie.get("overview"),
            "publish_year": int(year) if year.isdigit() else None,
            "cover_url": cover_url,
        }, status=resp.status_code)
    except Exception:
        return provider_result.transport_failed("tmdb", status=resp.status_code)


async def search_movies(
    query: str, api_key: str, client: httpx.AsyncClient,
    limit: int | None = 10,
    *, page: int = 1,
    on_total_pages: Callable[[int], None] | None = None,
) -> provider_result.ProviderResult:
    """Search TMDb by title, returning a `ProviderResult` (`provider="tmdb"`)
    whose payload is a **list** of movie dicts — unlike `lookup_by_title`,
    whose payload is a single dict (G45).

    Classified the same way `lookup_by_title` is:
    `rejected` for 401/403 (`_AUTH_STATUSES`), `rate_limited` for a 429 (both
    via `provider_result.classify_response`, auth outranking the rate-limit
    signal on the same response), `transport_failed` for a dead socket or any
    other exception raised by the request itself, `transport_failed` carrying the
    status for a 5xx, any other refused query (400, 404, 422 — see `_refused`)
    and a 200 whose body cannot be read, `no_match` only for a 200 whose parsed
    movie list is empty (or whose entries all lack a title), and `found` for a
    200 with at least one movie — payload the `list[dict]` built below.

    `limit=None` returns the whole page unsliced; an int keeps the first
    `limit` results.

    `page` selects the TMDb result page; `page=1` sends no `page` key, so a
    page-1 request is byte-identical to what it was before. `on_total_pages`,
    when given, is called once with TMDb's `total_pages` (an int >= 1, else 1)
    after the movie list is built and non-empty. It is never called on
    `no_match`, `rejected`, `rate_limited` or `transport_failed`. The page
    count travels beside the payload, through `on_total_pages`, never inside
    it (G45). The callback runs inside the parse `try`, so a callback that
    raises lands in the parse exit, `transport_failed` (one failure contract, G47).
    Logs nothing: neither URL nor params may reach a log line (G76).
    """
    extra_params, headers = _auth(api_key)
    params = {"query": query, **extra_params}
    if page != 1:
        params["page"] = page
    try:
        resp = await outbound.fetch(
            client, "GET",
            _search_url(),
            params=params,
            headers=headers,
            timeout=10,
        )
    except Exception:
        return provider_result.transport_failed("tmdb")

    classified = provider_result.classify_response("tmdb", resp, auth_statuses=_AUTH_STATUSES)
    if classified is not None:
        return _refused(classified)

    try:
        body = resp.json()
        results = body["results"]
        if not isinstance(results, list):
            raise ValueError("tmdb results is not a list")
        if limit is not None:
            results = results[:limit]
        movies = []
        for movie in results:
            title = movie.get("title")
            if not title:
                continue
            cover_url = image_url(movie["poster_path"]) if movie.get("poster_path") else None
            year = (movie.get("release_date") or "")[:4]
            movies.append({
                "tmdb_id": movie.get("id"),
                "title": title,
                "description": movie.get("overview"),
                "publish_year": int(year) if year.isdigit() else None,
                "cover_url": cover_url,
            })
        if not movies:
            return provider_result.no_match("tmdb", status=resp.status_code)
        if on_total_pages is not None:
            total = body.get("total_pages")
            on_total_pages(total if isinstance(total, int) and not isinstance(total, bool) and total >= 1 else 1)
        return provider_result.found("tmdb", movies, status=resp.status_code)
    except Exception:
        return provider_result.transport_failed("tmdb", status=resp.status_code)


def _identified(data, field: str, expected: int) -> bool:
    """True only when `data` is a dict whose `field` is an int (not a bool) equal to `expected`.

    A detail call answers `found` only for the record it asked for: a 200
    whose body names another record, or none, is not that record's details.
    """
    if not isinstance(data, dict):
        return False
    value = data.get(field)
    return isinstance(value, int) and not isinstance(value, bool) and value == expected


async def movie_details(
    tmdb_id: int, api_key: str, client: httpx.AsyncClient,
) -> provider_result.ProviderResult:
    """Fetch one film's details (director, runtime) from TMDb (`provider="tmdb"`).

    Calls `/movie/{id}` with `append_to_response=credits`. `found`'s payload is
    a **dict**: `tmdb_id`, `title`, `description`, `publish_year`, `cover_url`,
    `duration_mins` (`runtime` when a positive int, else `None`) and
    `directors` (crew with `job == "Director"` joined by ", ", else `None`).

    Failure contract, every exit: a non-int (or bool) or non-positive `tmdb_id`
    is `no_match` with no request made; 401/403 is `rejected`; 429 is
    `rate_limited`; a 5xx, any other refused query (400, 422) and a parse error are
    `transport_failed` carrying the status (`_refused`); a 404 alone is `no_match`
    (a deleted TMDb id is "no such film"); any exception from the request is
    `transport_failed`. A 200 is `found` only when the body's `id` is an int
    equal to the requested `tmdb_id` (`_identified`): an empty body, a body with
    no `id`, a different or non-int `id`, or a non-dict body is `transport_failed`
    carrying the 200. The payload's `tmdb_id` is the id the body returned. A failure never stops the
    caller filing the search hit's own fields. Logs nothing: the v3 key rides
    in the query string, so neither URL nor params may reach a log line.
    """
    if not isinstance(tmdb_id, int) or isinstance(tmdb_id, bool) or tmdb_id <= 0:
        return provider_result.no_match("tmdb")
    extra_params, headers = _auth(api_key)
    try:
        resp = await outbound.fetch(
            client, "GET",
            f"{config.tmdb_url()}/movie/{tmdb_id}",
            params={"append_to_response": "credits", **extra_params},
            headers=headers,
            timeout=10,
        )
    except Exception:
        return provider_result.transport_failed("tmdb")

    classified = provider_result.classify_response("tmdb", resp, auth_statuses=_AUTH_STATUSES)
    if classified is not None:
        return _refused(classified, miss_statuses=(404,))

    try:
        data = resp.json()
        if not _identified(data, "id", tmdb_id):
            return provider_result.transport_failed("tmdb", status=resp.status_code)
        runtime = data.get("runtime")
        duration = runtime if isinstance(runtime, int) and not isinstance(runtime, bool) and 0 < runtime < 10_000 else None
        crew = (data.get("credits") or {}).get("crew") or []
        names = [c["name"] for c in crew if c.get("job") == "Director" and c.get("name")]
        year = (data.get("release_date") or "")[:4]
        return provider_result.found("tmdb", {
            "tmdb_id": data["id"],
            "title": data.get("title", ""),
            "description": data.get("overview"),
            "publish_year": int(year) if year.isdigit() else None,
            "cover_url": image_url(data["poster_path"]) if data.get("poster_path") else None,
            "duration_mins": duration,
            "directors": ", ".join(names) or None,
        }, status=resp.status_code)
    except Exception:
        return provider_result.transport_failed("tmdb", status=resp.status_code)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_id(value) -> bool:
    return _is_int(value) and value > 0


async def search_tv(
    query: str, api_key: str, client: httpx.AsyncClient,
    limit: int | None = 10,
    *, on_total_pages: Callable[[int], None] | None = None,
) -> provider_result.ProviderResult:
    """Search TMDb TV series by title (`provider="tmdb"`); payload is a **list** (G45).

    Each entry is `{kind: "tv", tmdb_id, title (name), description (overview),
    publish_year (first_air_date), cover_url}`. Entries without a `name` are
    dropped. `limit=None` returns the whole page unsliced.

    Failure contract, every exit: 401/403 is `rejected`; 429 is `rate_limited`;
    a dead socket or any exception from the request is `transport_failed`; a 5xx,
    any other refused query (400, 404, 422 — `_refused`), a body whose `results`
    is missing or not a list, and any parse error are `transport_failed`
    carrying the status; a 200 with no usable entry is `no_match`; otherwise
    `found`. `on_total_pages`, when given, is called once with TMDb's
    `total_pages` (an int >= 1, else 1), only on a non-empty `found`, inside the
    parse `try` (a raising callback lands in `transport_failed`). There is no
    `page` parameter. Logs nothing: the v3 key rides in the query string (G76).
    """
    extra_params, headers = _auth(api_key)
    try:
        resp = await outbound.fetch(
            client, "GET",
            _tv_search_url(),
            params={"query": query, **extra_params},
            headers=headers,
            timeout=10,
        )
    except Exception:
        return provider_result.transport_failed("tmdb")

    classified = provider_result.classify_response("tmdb", resp, auth_statuses=_AUTH_STATUSES)
    if classified is not None:
        return _refused(classified)

    try:
        body = resp.json()
        results = body["results"]
        if not isinstance(results, list):
            raise ValueError("tmdb results is not a list")
        if limit is not None:
            results = results[:limit]
        shows = []
        for show in results:
            name = show.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            if not _valid_id(show.get("id")):
                # No usable id: neither the seasons panel nor the pick
                # route's re-fetch can address it.
                continue
            year = (show.get("first_air_date") or "")[:4]
            shows.append({
                "kind": "tv",
                "tmdb_id": show.get("id"),
                "title": name,
                "description": show.get("overview"),
                "publish_year": int(year) if year.isdigit() else None,
                "cover_url": image_url(show["poster_path"]) if show.get("poster_path") else None,
            })
        if not shows:
            return provider_result.no_match("tmdb", status=resp.status_code)
        if on_total_pages is not None:
            total = body.get("total_pages")
            on_total_pages(total if _is_int(total) and total >= 1 else 1)
        return provider_result.found("tmdb", shows, status=resp.status_code)
    except Exception:
        return provider_result.transport_failed("tmdb", status=resp.status_code)


async def tv_details(
    tv_id: int, api_key: str, client: httpx.AsyncClient,
) -> provider_result.ProviderResult:
    """Fetch one TV series' details from TMDb `/tv/{id}` (`provider="tmdb"`).

    `found`'s payload is a **dict**: `tmdb_id` (the id the body returned),
    `title`, `description`, `publish_year` (`first_air_date`), `cover_url`,
    `creators` (`created_by[].name` joined ", ", else `None`) and `seasons`, a
    list of `{season_number, name, publish_year (air_date), cover_url,
    episode_count}` (entries without an int `season_number` skipped, season 0
    kept; a non-list `seasons` is `[]`).

    Failure contract, every exit: a non-int (or bool) or non-positive `tv_id` is
    `no_match` with no request made; 401/403 is `rejected`; 429 is
    `rate_limited`; a 5xx, any other refused query (400, 422) and a parse error
    are `transport_failed` carrying the status (`_refused`); a 404 alone is
    `no_match`; an exception from the request is `transport_failed`. A 200 is
    `found` only when the body's `id` is an int equal to `tv_id` (`_identified`);
    anything else (`{}`, no id, another id, a string id, a non-dict) is
    `transport_failed` carrying the 200. Logs nothing: the v3 key rides in the
    query string (G76).
    """
    if not _valid_id(tv_id):
        return provider_result.no_match("tmdb")
    extra_params, headers = _auth(api_key)
    try:
        resp = await outbound.fetch(
            client, "GET",
            f"{config.tmdb_url()}/tv/{tv_id}",
            params=extra_params,
            headers=headers,
            timeout=10,
        )
    except Exception:
        return provider_result.transport_failed("tmdb")

    classified = provider_result.classify_response("tmdb", resp, auth_statuses=_AUTH_STATUSES)
    if classified is not None:
        return _refused(classified, miss_statuses=(404,))

    try:
        data = resp.json()
        if not _identified(data, "id", tv_id):
            return provider_result.transport_failed("tmdb", status=resp.status_code)
        creators = data.get("created_by")
        names = [c["name"] for c in creators if isinstance(c, dict) and c.get("name")] if isinstance(creators, list) else []
        raw_seasons = data.get("seasons")
        seasons = []
        for season in raw_seasons if isinstance(raw_seasons, list) else []:
            if (not isinstance(season, dict) or not _is_int(season.get("season_number"))
                    or season["season_number"] < 0):
                continue
            year = (season.get("air_date") or "")[:4]
            seasons.append({
                "season_number": season["season_number"],
                "name": season["name"] if isinstance(season.get("name"), str) else None,
                "publish_year": int(year) if year.isdigit() else None,
                "cover_url": image_url(season["poster_path"]) if season.get("poster_path") else None,
                "episode_count": season.get("episode_count"),
            })
        year = (data.get("first_air_date") or "")[:4]
        return provider_result.found("tmdb", {
            "tmdb_id": data["id"],
            "title": data["name"] if isinstance(data.get("name"), str) else "",
            "description": data.get("overview"),
            "publish_year": int(year) if year.isdigit() else None,
            "cover_url": image_url(data["poster_path"]) if data.get("poster_path") else None,
            "creators": ", ".join(names) or None,
            "seasons": seasons,
        }, status=resp.status_code)
    except Exception:
        return provider_result.transport_failed("tmdb", status=resp.status_code)


async def season_details(
    tv_id: int, season_number: int, api_key: str, client: httpx.AsyncClient,
) -> provider_result.ProviderResult:
    """Fetch one season from TMDb `/tv/{id}/season/{n}` (`provider="tmdb"`).

    `found`'s payload is a **dict**: `season_number`, `name`, `description`,
    `publish_year` (`air_date`), `cover_url`, `episode_count` (`len(episodes)`
    when a list, else `None`) and `duration_mins` — the sum of `episodes[].runtime`
    only when every episode has a positive int runtime under 10_000, else
    `None` (a partial sum is a wrong number, G46).

    Failure contract, every exit: a bad `tv_id` (as `tv_details`) or a
    `season_number` that is not an int (or bool) `>= 0` is `no_match` with no
    request made; 401/403 is `rejected`; 429 is `rate_limited`; a 5xx, any other
    refused query and a parse error are `transport_failed` carrying the status;
    a 404 alone is `no_match`; an exception from the request is
    `transport_failed`. A 200 is `found` only when the body's `season_number`
    is an int equal to the requested one (`_identified`); anything else is
    `transport_failed` carrying the 200. Logs nothing (G76).
    """
    if not _valid_id(tv_id) or not _is_int(season_number) or season_number < 0:
        return provider_result.no_match("tmdb")
    extra_params, headers = _auth(api_key)
    try:
        resp = await outbound.fetch(
            client, "GET",
            f"{config.tmdb_url()}/tv/{tv_id}/season/{season_number}",
            params=extra_params,
            headers=headers,
            timeout=10,
        )
    except Exception:
        return provider_result.transport_failed("tmdb")

    classified = provider_result.classify_response("tmdb", resp, auth_statuses=_AUTH_STATUSES)
    if classified is not None:
        return _refused(classified, miss_statuses=(404,))

    try:
        data = resp.json()
        if not _identified(data, "season_number", season_number):
            return provider_result.transport_failed("tmdb", status=resp.status_code)
        episodes = data.get("episodes")
        count = len(episodes) if isinstance(episodes, list) else None
        duration = None
        if isinstance(episodes, list) and episodes:
            runtimes = [e.get("runtime") if isinstance(e, dict) else None for e in episodes]
            if all(_is_int(r) and 0 < r < 10_000 for r in runtimes):
                duration = sum(runtimes)
        year = (data.get("air_date") or "")[:4]
        return provider_result.found("tmdb", {
            "season_number": data["season_number"],
            "name": data["name"] if isinstance(data.get("name"), str) else None,
            "description": data.get("overview"),
            "publish_year": int(year) if year.isdigit() else None,
            "cover_url": image_url(data["poster_path"]) if data.get("poster_path") else None,
            "episode_count": count,
            "duration_mins": duration,
        }, status=resp.status_code)
    except Exception:
        return provider_result.transport_failed("tmdb", status=resp.status_code)


async def search_posters(tmdb_id: int, api_key: str, client: httpx.AsyncClient, limit: int = 12) -> list[dict]:
    """List a movie's available posters from TMDb's `/movie/{id}/images` endpoint.

    Returns a `list[dict]`, each entry `{"file_path", "iso_639_1", "width",
    "height"}` straight from TMDb's `posters` array — read with `.get()`
    throughout, since the shape here is documented rather than freshly
    re-verified against a live key. Entries with no `file_path` are skipped,
    and the list is capped at `limit`. Building a display-ready candidate
    (`url`/`thumbnail`/`source`) is the caller's job, not this client's.

    `[]` on anything that goes wrong: non-200 (401/403 included), a malformed
    JSON body, or a transport exception. This never signals a rejected
    credential the way `lookup_by_title` and `search_movies` do, and it does
    not need to: it is only ever reached as the *second* leg of
    `covers._tmdb_candidates`, after `search_movies` already answered `found`
    with the same key. A credential this call could report as rejected would
    have been reported one call earlier.
    """
    extra_params, headers = _auth(api_key)
    try:
        resp = await outbound.fetch(
            client, "GET",
            f"{config.tmdb_url()}/movie/{tmdb_id}/images",
            params=extra_params,
            headers=headers,
            timeout=10,
        )
        if resp.status_code != 200:
            return []
        posters = resp.json().get("posters", [])
        results = []
        for poster in posters:
            file_path = poster.get("file_path")
            if not file_path:
                continue
            results.append({
                "file_path": file_path,
                "iso_639_1": poster.get("iso_639_1"),
                "width": poster.get("width"),
                "height": poster.get("height"),
            })
            if len(results) >= limit:
                break
        return results
    except Exception:
        return []


async def test_key(api_key: str, client: httpx.AsyncClient) -> dict:
    """Probe TMDb with a credential and report whether it works.

    Lives here, beside `_auth`, so the Settings "Test key" button and the real
    lookup cannot authenticate differently — the old router-side copy reported
    success for keys every lookup rejected. Returns the `{ok, message}` shape
    `static/js/components-settings.js` reads.
    """
    if why := sendable.problem(api_key):
        return {"ok": False, "message": why}
    extra_params, headers = _auth(api_key)
    try:
        resp = await outbound.fetch(
            client, "GET",
            _search_url(),
            params={"query": "The Matrix", **extra_params},
            headers=headers,
            timeout=10,
        )
        if resp.status_code == 200:
            count = resp.json().get("total_results", 0)
            return {"ok": True, "message": i18n.ngettext(
                "Key is valid (%(count)s result)", "Key is valid (%(count)s results)",
                count if isinstance(count, int) else 0) % {"count": count}}
        elif resp.status_code in _AUTH_STATUSES:
            return {"ok": False, "message": i18n.gettext("Invalid API key")}
        else:
            return {"ok": False, "message": i18n.gettext("Unexpected response: HTTP %(code)s") % {"code": resp.status_code}}
    except Exception:
        return {"ok": False, "message": i18n.gettext("Connection failed — check network")}
