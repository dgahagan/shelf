"""MusicBrainz and Cover Art Archive integration for Shelf music releases.

MusicBrainz is the canonical identity source for music in Shelf. A Shelf
``items`` row represents an exact catalogued release; ``music_releases`` stores
that release's MusicBrainz identity and Release Group. Multiple physical or
digital formats can therefore share a Release Group while retaining distinct
release metadata and track lists.

All public requests use ``app.services.outbound``. MusicBrainz requires a
meaningful User-Agent and no more than one request per second for ordinary
clients; the identifying header lives here and the host interval is supplied
through Shelf's normal outbound rate-limit configuration.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app import config
from app.services import outbound, provider_result

logger = logging.getLogger(__name__)

USER_AGENT = "Shelf/1.0 (https://github.com/dgahagan/shelf)"

_RELEASE_INCLUDES = "artist-credits+labels+recordings+release-groups"


def _headers() -> dict[str, str]:
    return {"User-Agent": USER_AGENT, "Accept": "application/json"}


def _artist_credit(value: Any) -> str | None:
    if not isinstance(value, list):
        return None
    parts: list[str] = []
    for credit in value:
        if not isinstance(credit, dict):
            continue
        name = credit.get("name")
        if not name and isinstance(credit.get("artist"), dict):
            name = credit["artist"].get("name")
        if name:
            parts.append(str(name))
        join = credit.get("joinphrase")
        if join:
            parts.append(str(join))
    text = "".join(parts).strip()
    return text or None


def _first_label(release: dict) -> tuple[str | None, str | None]:
    for entry in release.get("label-info") or []:
        if not isinstance(entry, dict):
            continue
        label = entry.get("label") or {}
        name = label.get("name") if isinstance(label, dict) else None
        catno = entry.get("catalog-number")
        if name or catno:
            return (str(name) if name else None, str(catno) if catno else None)
    return None, None


def _release_group(release: dict) -> tuple[str | None, str | None, str | None]:
    group = release.get("release-group") or {}
    if not isinstance(group, dict):
        return None, None, None
    secondary = group.get("secondary-types") or []
    release_type = group.get("primary-type")
    if secondary:
        suffix = ", ".join(str(v) for v in secondary if v)
        if suffix:
            release_type = f"{release_type} · {suffix}" if release_type else suffix
    return group.get("id"), release_type, group.get("first-release-date")


def _normalise_medium(medium: dict, fallback_position: int) -> dict:
    tracks: list[dict] = []
    for index, track in enumerate(medium.get("tracks") or [], start=1):
        if not isinstance(track, dict):
            continue
        recording = track.get("recording") or {}
        tracks.append({
            "position": index,
            # Text deliberately preserves vinyl positions such as A1/B2.
            "number": str(track.get("number") or index),
            "title": track.get("title") or recording.get("title") or "Untitled",
            "artist_credit": _artist_credit(track.get("artist-credit"))
                or _artist_credit(recording.get("artist-credit")),
            "duration_ms": track.get("length") or recording.get("length"),
            "musicbrainz_recording_id": recording.get("id"),
        })
    return {
        "position": medium.get("position") or fallback_position,
        "format": medium.get("format"),
        "title": medium.get("title"),
        "track_count": medium.get("track-count") or len(tracks),
        "tracks": tracks,
    }


def normalise_release(release: dict) -> dict:
    """Convert a MusicBrainz release payload into Shelf's music shape."""
    label, catalog_number = _first_label(release)
    group_id, release_type, first_release_date = _release_group(release)
    media = [
        _normalise_medium(medium, index)
        for index, medium in enumerate(release.get("media") or [], start=1)
        if isinstance(medium, dict)
    ]
    format_names = [m.get("format") for m in media if m.get("format")]
    return {
        "title": release.get("title") or "Untitled",
        "artist_credit": _artist_credit(release.get("artist-credit")),
        "musicbrainz_release_id": release.get("id"),
        "musicbrainz_release_group_id": group_id,
        "release_type": release_type,
        "release_status": release.get("status"),
        "release_date": release.get("date"),
        "first_release_date": first_release_date,
        "country": release.get("country"),
        "label": label,
        "catalog_number": catalog_number,
        "barcode": release.get("barcode"),
        "packaging": release.get("packaging"),
        "media_count": len(media),
        "format_summary": ", ".join(dict.fromkeys(format_names)) if format_names else None,
        "media": media,
        "source": "musicbrainz",
    }


def _search_summary(release: dict) -> dict:
    normalised = normalise_release(release)
    return {
        key: normalised.get(key)
        for key in (
            "title", "artist_credit", "musicbrainz_release_id",
            "musicbrainz_release_group_id", "release_type", "release_status",
            "release_date", "country", "label", "catalog_number", "barcode",
            "packaging", "media_count", "format_summary",
        )
    }


async def _request_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, str] | None = None,
    provider: str = "musicbrainz",
    follow_redirects: bool = False,
) -> provider_result.ProviderResult:
    try:
        resp = await outbound.fetch(
            client,
            "GET",
            url,
            params=params,
            headers=_headers(),
            timeout=15,
            follow_redirects=follow_redirects,
        )
    except (httpx.ConnectError, httpx.TimeoutException):
        return provider_result.transport_failed(provider)
    except Exception:
        logger.debug("%s request failed", provider, exc_info=True)
        return provider_result.transport_failed(provider)

    classified = provider_result.classify_response(provider, resp)
    if classified is not None:
        return classified
    try:
        return provider_result.found(provider, resp.json(), status=resp.status_code)
    except ValueError:
        return provider_result.transport_failed(provider)


async def search_releases(
    query: str,
    client: httpx.AsyncClient,
    *,
    artist: str | None = None,
    barcode: str | None = None,
    catalog_number: str | None = None,
    limit: int = 15,
) -> provider_result.ProviderResult:
    """Search exact MusicBrainz releases, not Release Groups."""
    clauses: list[str] = []
    if barcode:
        clauses.append(f'barcode:"{barcode.strip()}"')
    if catalog_number:
        clauses.append(f'catno:"{catalog_number.strip()}"')
    if query and query.strip():
        clauses.append(f'release:"{query.strip()}"')
    if artist and artist.strip():
        clauses.append(f'artist:"{artist.strip()}"')
    if not clauses:
        return provider_result.no_match("musicbrainz")

    result = await _request_json(
        client,
        f"{config.musicbrainz_url()}/release/",
        params={
            "query": " AND ".join(clauses),
            "fmt": "json",
            "limit": str(max(1, min(limit, 100))),
        },
    )
    if not result.found:
        return result
    if not isinstance(result.payload, dict):
        return provider_result.transport_failed("musicbrainz")
    releases = result.payload.get("releases") or []
    return result.with_payload([
        _search_summary(r) for r in releases if isinstance(r, dict)
    ])


async def search_by_barcode(
    barcode: str, client: httpx.AsyncClient, *, limit: int = 15
) -> provider_result.ProviderResult:
    return await search_releases("", client, barcode=barcode, limit=limit)


async def search_by_catalog_number(
    catalog_number: str,
    client: httpx.AsyncClient,
    *,
    artist: str | None = None,
    limit: int = 15,
) -> provider_result.ProviderResult:
    return await search_releases(
        "", client, artist=artist, catalog_number=catalog_number, limit=limit
    )


async def lookup_release(
    release_id: str, client: httpx.AsyncClient
) -> provider_result.ProviderResult:
    release_id = (release_id or "").strip()
    if not release_id:
        return provider_result.no_match("musicbrainz")
    result = await _request_json(
        client,
        f"{config.musicbrainz_url()}/release/{release_id}",
        params={"inc": _RELEASE_INCLUDES, "fmt": "json"},
    )
    if not result.found:
        return result
    if not isinstance(result.payload, dict) or not result.payload.get("id"):
        return provider_result.no_match("musicbrainz")
    return result.with_payload(normalise_release(result.payload))


def _https(url):
    """The archive's JSON names its images over `http://`; the cover
    allowlist accepts https only, and the archive serves both."""
    if isinstance(url, str) and url.startswith("http://"):
        return "https://" + url[len("http://"):]
    return url


async def cover_art(
    release_id: str, client: httpx.AsyncClient
) -> provider_result.ProviderResult:
    """Return Cover Art Archive candidates for one exact MusicBrainz release."""
    release_id = (release_id or "").strip()
    if not release_id:
        return provider_result.no_match("coverartarchive")
    result = await _request_json(
        client,
        f"{config.coverart_url()}/release/{release_id}",
        provider="coverartarchive",
        # The archive answers 307 to its Internet Archive item (index.json).
        follow_redirects=True,
    )
    if not result.found:
        if result.status == 404:
            return provider_result.found("coverartarchive", [], status=404)
        return result

    if not isinstance(result.payload, dict) or not isinstance(result.payload.get("images"), list):
        return provider_result.transport_failed("coverartarchive")
    if "release" in result.payload and _https(result.payload["release"]) != f"https://musicbrainz.org/release/{release_id}":
        return provider_result.transport_failed("coverartarchive")
    images = result.payload["images"]
    candidates: list[dict] = []
    for image in images:
        if not isinstance(image, dict) or not isinstance(image.get("image"), str):
            continue
        thumbnails = image.get("thumbnails") or {}
        if not isinstance(thumbnails, dict) or not isinstance(image.get("types", []), list):
            continue
        thumbnails = {k: v for k, v in thumbnails.items() if isinstance(v, str)}
        full = image.get("image")
        thumb = _https(thumbnails.get("500") or thumbnails.get("250") or full)
        full = _https(full)
        if not full:
            continue
        candidates.append({
            "url": full,
            "thumbnail": thumb,
            # What a cover downloads: an original can be tens of megabytes,
            # past the cover cap and slow to fetch; 1200px is the archive's
            # largest derivative (test drive, Observation 1).
            "cover_url": _https(thumbnails.get("1200") or thumbnails.get("500")
                                or thumbnails.get("large")) or full,
            "front": image.get("front") is True,
            "back": image.get("back") is True,
            "types": [v for v in image.get("types", []) if isinstance(v, str)],
            "comment": image["comment"] if isinstance(image.get("comment"), str) else "",
            "source": "Cover Art Archive",
        })
    candidates.sort(key=lambda c: (not c["front"], c["back"]))
    return result.with_payload(candidates)
