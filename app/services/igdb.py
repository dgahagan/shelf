"""IGDB API client for video game metadata lookup.

Uses the Twitch OAuth flow to authenticate with IGDB (igdb.com).
Supports searching games by title + platform, and looking up by IGDB game ID.
"""

import logging
import time

import httpx

from app import i18n
from app.services import outbound, provider_result, sendable

logger = logging.getLogger(__name__)

TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
IGDB_API_URL = "https://api.igdb.com/v4"
IGDB_IMAGE_ROOT = "https://images.igdb.com/igdb/image/upload"
# Kept as its own constant — app/services/covers.py's cover-allowlist comment
# names it by this name, and callers that only ever wanted the default cover
# size still read more plainly as IGDB_IMAGE_BASE than as image_url(..., "t_cover_big").
IGDB_IMAGE_BASE = f"{IGDB_IMAGE_ROOT}/t_cover_big/"

# Cached OAuth tokens, keyed on (client_id, client_secret) -> (token, expires)
_token_cache: dict[tuple[str, str], tuple[str, float]] = {}

# What "Twitch rejected these credentials" looks like on the wire. 400 is here
# and absent from tmdb's list because the Twitch client-credentials endpoint
# answers a bad client_id/client_secret with `400 Bad Request`, not `401`;
# 401 and 403 are carried for the same reason TMDb carries them.
_AUTH_STATUSES = (400, 401, 403)

# The same question asked of the *search* endpoint, and the answer differs by
# one status. IGDB's `/games` answers a malformed Apicalypse query with 400 —
# a Shelf bug, not a rejected credential — so folding 400 in here would send a
# user to Settings to fix a key that is working, for a defect in our own query
# builder. A 400 on the search leg stays `no_match` and keeps its debug log.
_SEARCH_AUTH_STATUSES = (401, 403)


# Map our platform slugs to IGDB platform IDs
# See: https://api-docs.igdb.com/#platform
PLATFORM_IDS = {
    "atari2600": 59,
    "atari5200": 66,
    "atari7800": 60,
    "nes": 18,
    "snes": 19,
    "n64": 4,
    "gamecube": 21,
    "wii": 5,
    "wiiu": 41,
    "switch": 130,
    "gameboy": 33,
    "gba": 24,
    "nds": 20,
    "3ds": 37,
    "genesis": 29,
    "saturn": 32,
    "dreamcast": 23,
    "ps1": 7,
    "ps2": 8,
    "ps3": 9,
    "ps4": 48,
    "ps5": 167,
    "psp": 38,
    "vita": 46,
    "xbox": 11,
    "xbox360": 12,
    "xboxone": 49,
    "xboxsx": 169,
    "pc": 6,
}


def image_url(image_id: str, size: str = "t_cover_big") -> str:
    """Build a full IGDB image URL from an `image_id` and a size token (e.g.
    `t_cover_big`, `t_1080p`). Plain join of root, size, and id."""
    return f"{IGDB_IMAGE_ROOT}/{size}/{image_id}.jpg"


async def _get_token(
    client_id: str, client_secret: str, client: httpx.AsyncClient,
) -> provider_result.ProviderResult:
    """Get or refresh the Twitch OAuth token for IGDB access.

    Returns a `ProviderResult` (`provider="igdb"`) whose payload is the token
    string. `rejected` when Twitch refuses the credential pair, `rate_limited`
    when the token endpoint 429s — a channel it never had, which is why a
    spent Twitch quota used to render as "no such game" (issue #49 part 1) —
    `no_match` for any other non-200 that is not a 5xx, and `transport_failed`
    (with its status for a 5xx) for a blip or an unparseable body. Every consumer projects its own contract from this.
    """
    if sendable.problem(client_id) or sendable.problem(client_secret):
        # Both go in a form field here, which holds anything; the id is in a
        # header afterwards, which does not.
        return provider_result.rejected("igdb", status=None)
    key = (client_id, client_secret)
    cached = _token_cache.get(key)
    if cached and time.time() < cached[1] - 60:
        return provider_result.found("igdb", cached[0])

    try:
        resp = await outbound.fetch(
            client, "POST",
            TWITCH_TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "client_credentials",
            },
            timeout=10,
        )
    except Exception:
        logger.debug("IGDB token error", exc_info=True)
        # A network blip is not a credential problem.
        return provider_result.transport_failed("igdb")

    # Outside the parse handler on purpose. Before this the whole body sat in
    # one `try/except Exception`, so a raise here was caught eight lines later
    # and a rejected credential was indistinguishable from a miss (issue #42).
    classified = provider_result.classify_response(
        "igdb", resp, auth_statuses=_AUTH_STATUSES
    )
    if classified is not None:
        if classified.outcome == "rejected":
            logger.warning("Twitch rejected the IGDB credentials (HTTP %d)", resp.status_code)
        else:
            logger.warning("IGDB token request failed: HTTP %d", resp.status_code)
        return classified

    try:
        data = resp.json()
        token = data["access_token"]
        expires = time.time() + data.get("expires_in", 3600)
        _token_cache[key] = (token, expires)
        return provider_result.found("igdb", token, status=resp.status_code)
    except Exception:
        logger.debug("IGDB token parse error", exc_info=True)
        return provider_result.transport_failed("igdb")


def _classify_search(
    resp, key: tuple[str, str]
) -> provider_result.ProviderResult | None:
    """Classify a `/games` response, or `None` for a 200 the caller must read.

    Shared by `search_games` and `search_game_art` so the two cannot drift —
    they had drifted before, which is how a rejected credential stayed
    invisible on the cover picker after the scan card learned to say it.

    A `rejected` verdict **evicts the cached token** before returning. The
    token itself is usually still unexpired, so without the eviction a Twitch
    app whose access was revoked keeps re-presenting the same dead bearer
    until the cache entry ages out on its own — and the user has no way to
    retry short of restarting the app. Evicting means the next call
    re-exchanges, which is the exchange it would have needed anyway.
    """
    if resp.status_code in _SEARCH_AUTH_STATUSES:
        _token_cache.pop(key, None)
        logger.warning(
            "IGDB rejected the access token (HTTP %d) — evicted, next call re-exchanges",
            resp.status_code,
        )
        return provider_result.rejected("igdb", status=resp.status_code)
    if resp.status_code != 200:
        logger.debug("IGDB search failed: HTTP %d — %s", resp.status_code, resp.text[:200])
    return provider_result.classify_response("igdb", resp)


async def search_games(
    title: str,
    client_id: str,
    client_secret: str,
    client: httpx.AsyncClient,
    platform: str | None = None,
    limit: int = 10,
) -> provider_result.ProviderResult:
    """Search IGDB for games by title, optionally filtered by platform.

    Returns a `ProviderResult` (`provider="igdb"`) whose **payload is a list**
    of dicts with: igdb_id, title, platform_names, publish_year, publisher,
    cover_url, summary. It stays a list rather than becoming a single dict —
    the router unwraps `[0]` itself (GOTCHAS G45).

    A non-`found` token result is returned **as it stands**, so a rejected
    credential, a spent Twitch quota and a dead socket each keep their own
    outcome instead of collapsing into "no such game" (issues #42, #49).
    """
    token_result = await _get_token(client_id, client_secret, client)
    if not token_result.found:
        return token_result
    token = token_result.payload

    headers = {
        "Client-ID": client_id,
        "Authorization": f"Bearer {token}",
    }

    # Build the IGDB API query
    parts = [
        f'search "{_escape(title)}"',
        "fields name, platforms.name, first_release_date, involved_companies.company.name, "
        "involved_companies.publisher, cover.image_id, summary, franchises.name",
    ]
    if platform and platform in PLATFORM_IDS:
        parts.append(f"where platforms = ({PLATFORM_IDS[platform]})")
    parts.append(f"limit {limit}")
    query = "; ".join(parts) + ";"

    try:
        resp = await outbound.fetch(
            client, "POST",
            f"{IGDB_API_URL}/games",
            headers=headers,
            content=query,
            timeout=10,
        )
        classified = _classify_search(resp, (client_id, client_secret))
        if classified is not None:
            return classified

        results = []
        for game in resp.json():
            results.append(_parse_game(game))
        if not results:
            return provider_result.no_match("igdb", status=resp.status_code)
        return provider_result.found("igdb", results, status=resp.status_code)
    except Exception:
        logger.debug("IGDB search error", exc_info=True)
        return provider_result.transport_failed("igdb")


async def search_game_art(
    title: str,
    client_id: str,
    client_secret: str,
    client: httpx.AsyncClient,
    *,
    platform: str | None = None,
    limit: int = 5,
) -> provider_result.ProviderResult:
    """Search IGDB for a game's cover and artwork image ids, for the cover
    picker gallery.

    Returns a `ProviderResult` (`provider="igdb"`) whose payload is a
    **list**, one dict per game — like `search_games` and unlike `lookup_game`
    (dict-or-`None`), so G45's shape question has the same answer here. Each
    entry is `{"title", "cover_image_id", "artwork_image_ids"}`, where
    `cover_image_id` is `None` when the game has no cover and
    `artwork_image_ids` is capped at 3. These are IGDB image ids, not URLs —
    turning them into display candidates (`url`/`thumbnail`/`source`) is the
    caller's job in `covers.py`, not this client's.

    **This never raises**, which is the half of the old contract that stays.
    What changed is the other half: it no longer answers `[]` for everything
    that went wrong. A non-`found` token result is returned as it stands; the
    search leg is classified by `_classify_search` exactly as `search_games`'
    is (including the token eviction on a rejection); a malformed body or a
    transport exception is `transport_failed`; and a 200 with no games is
    `no_match`. `covers.search_covers` carries the outcome onward, so the
    cover picker can tell a rejected key from a genuine miss.
    """
    token_result = await _get_token(client_id, client_secret, client)
    if not token_result.found:
        return token_result
    token = token_result.payload

    headers = {
        "Client-ID": client_id,
        "Authorization": f"Bearer {token}",
    }

    # Build the IGDB API query
    parts = [
        f'search "{_escape(title)}"',
        "fields name, cover.image_id, artworks.image_id",
    ]
    if platform and platform in PLATFORM_IDS:
        parts.append(f"where platforms = ({PLATFORM_IDS[platform]})")
    parts.append(f"limit {limit}")
    query = "; ".join(parts) + ";"

    try:
        resp = await outbound.fetch(
            client, "POST",
            f"{IGDB_API_URL}/games",
            headers=headers,
            content=query,
            timeout=10,
        )
        classified = _classify_search(resp, (client_id, client_secret))
        if classified is not None:
            return classified

        results = []
        for game in resp.json():
            cover = game.get("cover") or {}
            artworks = game.get("artworks") or []
            results.append({
                "title": game.get("name", ""),
                "cover_image_id": cover.get("image_id"),
                "artwork_image_ids": [
                    a["image_id"] for a in artworks if a.get("image_id")
                ][:3],
            })
        if not results:
            return provider_result.no_match("igdb", status=resp.status_code)
        return provider_result.found("igdb", results, status=resp.status_code)
    except Exception:
        logger.debug("IGDB art search error", exc_info=True)
        return provider_result.transport_failed("igdb")


async def lookup_game(
    igdb_id: int,
    client_id: str,
    client_secret: str,
    client: httpx.AsyncClient,
) -> dict | None:
    """Fetch full metadata for a single IGDB game by ID.

    `None` on a rejected credential as well as on a miss: its caller
    (`items_catalog.add_game_from_search`) has no handler, and propagating
    would turn *Add game from search* into a 500.
    """
    token_result = await _get_token(client_id, client_secret, client)
    if not token_result.found:
        return None
    token = token_result.payload

    headers = {
        "Client-ID": client_id,
        "Authorization": f"Bearer {token}",
    }

    query = (
        f"fields name, platforms.name, first_release_date, involved_companies.company.name, "
        f"involved_companies.publisher, involved_companies.developer, "
        f"cover.image_id, summary, franchises.name; "
        f"where id = {int(igdb_id)};"
    )

    try:
        resp = await outbound.fetch(
            client, "POST",
            f"{IGDB_API_URL}/games",
            headers=headers,
            content=query,
            timeout=10,
        )
        if resp.status_code != 200:
            logger.debug("IGDB lookup failed: HTTP %d", resp.status_code)
            return None
        data = resp.json()
        if not data:
            return None
        return _parse_game(data[0])
    except Exception:
        logger.debug("IGDB lookup error", exc_info=True)
        return None


async def test_credentials(client_id: str, client_secret: str, client: httpx.AsyncClient) -> dict:
    """Test IGDB credentials by requesting a token and making a test query.

    A rejected credential returns **exactly** what an absent token has always
    returned here. `items.py`'s Settings *Test Key* route has no handler, and
    that surface is the one issues #39 and #41 were about — it does not get a
    500 from this change.
    """
    if why := sendable.problem(client_id) or sendable.problem(client_secret):
        return {"ok": False, "message": why}
    token_result = await _get_token(client_id, client_secret, client)
    if not token_result.found:
        return {"ok": False, "message": i18n.gettext("Authentication failed — check Client ID and Secret")}
    token = token_result.payload

    # Quick test query
    try:
        resp = await outbound.fetch(
            client, "POST",
            f"{IGDB_API_URL}/games",
            headers={"Client-ID": client_id, "Authorization": f"Bearer {token}"},
            content="fields name; limit 1;",
            timeout=10,
        )
        if resp.status_code == 200:
            return {"ok": True, "message": i18n.gettext("Connected to IGDB successfully")}
        return {"ok": False, "message": i18n.gettext("IGDB query failed: HTTP %(code)s") % {"code": resp.status_code}}
    except Exception:
        # Never the error's text: it can quote a header, and so the key.
        return {"ok": False, "message": i18n.gettext("Connection failed — check network")}


def _parse_game(game: dict) -> dict:
    """Parse an IGDB game response into our standard metadata format."""
    # Extract publisher from involved_companies
    publisher = None
    developer = None
    for ic in game.get("involved_companies", []):
        company_name = ic.get("company", {}).get("name")
        if ic.get("publisher") and not publisher:
            publisher = company_name
        if ic.get("developer") and not developer:
            developer = company_name

    # Extract year from Unix timestamp
    publish_year = None
    frd = game.get("first_release_date")
    if frd:
        try:
            from datetime import datetime, timezone
            publish_year = datetime.fromtimestamp(frd, tz=timezone.utc).year
        except Exception:
            pass

    # Cover art URL
    cover_url = None
    cover = game.get("cover")
    if cover and cover.get("image_id"):
        cover_url = image_url(cover["image_id"])

    # Platform names
    platform_names = [p.get("name", "") for p in game.get("platforms", []) if p.get("name")]

    # Series / franchise
    series_name = None
    franchises = game.get("franchises", [])
    if franchises:
        series_name = franchises[0].get("name")

    return {
        "igdb_id": game.get("id"),
        "title": game.get("name", ""),
        "publisher": publisher,
        "developer": developer,
        "publish_year": publish_year,
        "description": game.get("summary"),
        "cover_url": cover_url,
        "platform_names": platform_names,
        "series_name": series_name,
    }


def _escape(s: str) -> str:
    """Escape a string for use in IGDB query syntax."""
    return s.replace("\\", "\\\\").replace('"', '\\"')
