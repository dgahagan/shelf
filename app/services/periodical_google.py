"""Google Books magazine search used only as an assisted confirmation path."""

import logging
import re

import httpx

from app.services import bib_normalize, googlebooks, outbound, provider_fields, provider_result

logger = logging.getLogger(__name__)
_VOLUME_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _issue_from_item(item: dict) -> dict | None:
    info = item.get("volumeInfo") if isinstance(item, dict) else None
    if not isinstance(info, dict):
        # A broken answer, not a miss: the callers report it as a failure.
        raise ValueError("Not a Google Books volume")
    if str(info.get("printType", "")).upper() != "MAGAZINE":
        return None
    title = bib_normalize.nfc(info.get("title") or "")
    volume_id = str(item.get("id") or "").strip()
    if not title or not _VOLUME_ID_RE.fullmatch(volume_id):
        return None

    issn = None
    for ident in provider_fields.objects(info.get("industryIdentifiers")):
        if str(ident.get("type", "")).upper() == "ISSN":
            issn = provider_fields.text(ident.get("identifier"))
            break

    published = (provider_fields.text(info.get("publishedDate")) or "").strip() or None
    year = None
    if published:
        match = re.search(r"(\d{4})", published)
        if match:
            year = int(match.group(1))

    cover_url = None
    for key in ("large", "medium", "thumbnail", "smallThumbnail"):
        value = provider_fields.text(provider_fields.record(info.get("imageLinks")).get(key))
        if value:
            cover_url = value.replace("http://", "https://")
            break

    language = provider_fields.text(info.get("language"))
    if language:
        from app.services.national import to_iso639_1
        language = to_iso639_1(language)

    # nfc() raises on a non-string, which would fail the whole search.
    publisher = info.get("publisher")
    publisher = bib_normalize.nfc(publisher) or None if isinstance(publisher, str) else None

    return {
        "google_volume_id": volume_id,
        "title": title,
        "publisher": publisher,
        "description": provider_fields.text(info.get("description")),
        "issn": issn,
        "issue_date": published,
        "publish_year": year,
        "page_count": provider_fields.whole(info.get("pageCount")),
        "cover_url": cover_url,
        "language": language,
    }


def _refusal(response: httpx.Response, api_key: str | None) -> provider_result.ProviderResult | None:
    """The result for an answer without a usable body, or None to read the body."""
    has_key = bool(googlebooks._api_headers(api_key))
    if not has_key and response.status_code in (401, 403):
        # Google refused to answer. Without a key there is none to correct, and it
        # is not a miss either.
        return provider_result.transport_failed("google", status=response.status_code)
    return provider_result.classify_response(
        "google", response, auth_statuses=googlebooks._AUTH_STATUSES if has_key else ()
    )


async def search_issues(
    query: str,
    client: httpx.AsyncClient,
    *,
    api_key: str | None = None,
    limit: int = 10,
) -> provider_result.ProviderResult:
    """Search only Google Books magazine titles, never broad full text."""
    value = (query or "").strip()
    if not value:
        return provider_result.no_match("google")
    try:
        response = await outbound.fetch(
            client,
            "GET",
            googlebooks.VOLUMES_URL,
            params={
                "q": f'intitle:"{value}"',
                "printType": "magazines",
                "maxResults": str(max(1, min(limit, 20))),
                "orderBy": "relevance",
            },
            headers=googlebooks._api_headers(api_key),
        )
    except Exception:
        logger.debug("Google Books periodical title search failed", exc_info=True)
        return provider_result.transport_failed("google")

    classified = _refusal(response, api_key)
    if classified is not None:
        return classified

    try:
        body = response.json()
        items = body.get("items")
        # Google leaves the list out when nothing matched, but still counts.
        if "items" not in body and provider_fields.whole(body.get("totalItems")) is not None:
            items = []
        if not isinstance(items, list):
            raise ValueError("No list of volumes in the Google Books answer")
        results, broken = [], None
        for item in items:
            try:
                issue = _issue_from_item(item)
            except Exception as exc:
                # One odd entry does not take the readable ones away.
                broken = exc
                continue
            if issue is not None:
                results.append(issue)
        if broken and not results:
            raise broken
    except Exception:
        logger.debug("Malformed Google Books periodical search response", exc_info=True)
        return provider_result.transport_failed("google", status=response.status_code)
    if not results:
        return provider_result.no_match("google", status=response.status_code)
    return provider_result.found("google", results, status=response.status_code)


async def lookup_issue(
    volume_id: str,
    client: httpx.AsyncClient,
    *,
    api_key: str | None = None,
) -> provider_result.ProviderResult:
    """Fetch the exact Google Books volume explicitly chosen by the user.

    Keep the provider's cover URL on the selected payload so confirmation can
    hand that exact image to Shelf's cover queue. The cover downloader applies
    its normal trusted-domain allowlist before any request is made.
    """
    volume_id = (volume_id or "").strip()
    if not _VOLUME_ID_RE.fullmatch(volume_id):
        return provider_result.no_match("google")
    try:
        response = await outbound.fetch(
            client,
            "GET",
            f"{googlebooks.VOLUMES_URL}/{volume_id}",
            headers=googlebooks._api_headers(api_key),
        )
    except Exception:
        logger.debug("Google Books periodical issue lookup failed", exc_info=True)
        return provider_result.transport_failed("google")

    classified = _refusal(response, api_key)
    if classified is not None:
        return classified
    try:
        issue = _issue_from_item(response.json())
    except Exception:
        logger.debug("Malformed Google Books periodical issue response", exc_info=True)
        return provider_result.transport_failed("google", status=response.status_code)
    if not issue:
        return provider_result.no_match("google", status=response.status_code)
    return provider_result.found("google", dict(issue), status=response.status_code)
