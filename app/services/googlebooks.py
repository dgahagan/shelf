import logging
import re

import httpx

from app import i18n
from app.config import HTTP_TIMEOUT
from app.services import authors as authors_svc
from app.services import isbn as isbn_svc, outbound, provider_result, sendable, title_match
from app.services.provider_fields import number, objects, record, text, texts, whole

logger = logging.getLogger(__name__)
VOLUMES_URL = "https://www.googleapis.com/books/v1/volumes"

# What Google Books answers with when it will not accept the credential.
# Measured against the live API (GOTCHAS G64): an invalid key comes back as
# 400 badRequest ("API key not valid"), never 401 or 403 — `lookup` and
# `test_connection` share this so the two cannot disagree about what counts
# as a rejection. `lookup` only applies it when a key was actually sent: an
# anonymous request answered 400 is a malformed query, not a bad credential.
_AUTH_STATUSES = (400, 401, 403)

_POSITION = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")


def _api_headers(api_key: str | None) -> dict[str, str]:
    """Return credential headers without ever putting the key in a URL."""
    key = (api_key or "").strip()
    return {"X-Goog-Api-Key": key} if key else {}


def _position(value) -> int | float | None:
    """A volume number from Google. A string counts only when the whole of it is
    a plain number: "1-3" or "Book 2" is no position."""
    if isinstance(value, str):
        value = value.strip()
        return number(float(value)) if _POSITION.fullmatch(value) else None
    return number(value)


def _volume_of(isbn: str, items: list[dict]) -> dict | None:
    """The first volume with a title that names this ISBN, in any written form,
    else the first that names no ISBN at all.

    None when the others all name another ISBN: Google answers with other books
    too, and a wrong book is worse than none."""
    def same(number: str):
        return isbn_svc.canonical_isbn_pair(number) or isbn_svc.normalize_isbn(number)

    without = None
    for info in (record(item.get("volumeInfo")) for item in items):
        if not text(info.get("title")):
            continue
        named = texts([ident.get("identifier") for ident in objects(info.get("industryIdentifiers"))
                       if ident.get("type") in ("ISBN_10", "ISBN_13")])
        if same(isbn) in map(same, named):
            return info
        if not named and without is None:
            without = info
    return without


async def lookup(
    isbn: str, client: httpx.AsyncClient,
    *, api_key: str | None = None,
) -> provider_result.ProviderResult:
    """Look up a book by ISBN via Google Books API.

    Never raises: the request and the response parse are each wrapped in
    their own catch-all handler, matching `dnb.lookup`'s contract — this sits
    in the ISBN cascade (`items_common._lookup_metadata`) and on the *Add by
    ISBN* path, neither of which handles an exception from here.

    Returns a `ProviderResult`: `found("google", metadata)` on a real hit;
    `rejected` for 400/401/403 when `api_key` was sent (G64); `rate_limited`
    for a 429; `transport_failed` for a dead socket or a 5xx (carrying its status);
    `no_match` for anything else, including a 200 with no usable title, or with
    only volumes of another ISBN (`_volume_of`).
    """
    try:
        resp = await outbound.fetch(
            client, "GET",
            VOLUMES_URL,
            params={"q": f"isbn:{isbn}"},
            headers=_api_headers(api_key),
        )
    except Exception:
        logger.debug("Google Books lookup failed for ISBN %s", isbn, exc_info=True)
        return provider_result.transport_failed("google")

    auth_statuses = _AUTH_STATUSES if _api_headers(api_key) else ()
    classified = provider_result.classify_response("google", resp, auth_statuses=auth_statuses)
    if classified is not None:
        logger.debug("Google Books lookup failed for ISBN %s: HTTP %d", isbn, resp.status_code)
        return classified

    try:
        data = resp.json()
        items = objects(data.get("items"))
        if not items:
            return provider_result.no_match("google", status=resp.status_code)

        info = _volume_of(isbn, items)
        if info is None:
            return provider_result.no_match("google", status=resp.status_code)
        title = text(info.get("title"))

        result = {
            "title": title,
            "subtitle": text(info.get("subtitle")),
            # A bare string (schema violation) is not taken as a name: the
            # book is kept without authors.
            "authors": authors_svc.join_names(texts(info.get("authors"))),
            "publisher": text(info.get("publisher")),
            "page_count": whole(info.get("pageCount")),
            "description": text(info.get("description")),
        }

        # Extract publish year
        year_match = re.search(r"(\d{4})", text(info.get("publishedDate")) or "")
        if year_match:
            result["publish_year"] = int(year_match.group(1))

        # Cover image URL
        image_links = record(info.get("imageLinks"))
        # Prefer larger images
        for key in ("large", "medium", "thumbnail", "smallThumbnail"):
            url = text(image_links.get(key))
            if url:
                # Google Books returns http URLs and small images by default
                # Replace zoom parameter for larger images
                url = url.replace("http://", "https://")
                if "zoom=1" in url:
                    url = url.replace("zoom=1", "zoom=2")
                result["cover_url"] = url
                break

        # ISBN identifiers
        for ident in objects(info.get("industryIdentifiers")):
            identifier = text(ident.get("identifier"))
            if identifier is None:
                continue
            if ident.get("type") == "ISBN_10":
                result["isbn10"] = identifier
            elif ident.get("type") == "ISBN_13":
                result["isbn"] = identifier

        # Edition language: BCP-47 (e.g. "de", "de-DE") -> ISO 639-1
        language = text(info.get("language"))
        if language:
            from app.services.national import to_iso639_1

            lang = to_iso639_1(language)
            if lang:
                result["language"] = lang

        # Series info from subtitle or title
        series = record(info.get("seriesInfo"))
        if series:
            result["series_name"] = text(series.get("title"))
            result["series_position"] = _position(series.get("bookDisplayNumber"))

        return provider_result.found("google", result, status=resp.status_code)
    except Exception:
        logger.debug("Google Books lookup: malformed response for ISBN %s", isbn, exc_info=True)
        return provider_result.no_match("google", status=resp.status_code)


async def search_by_title_author(
    title: str,
    author: str | None,
    client: httpx.AsyncClient,
    limit: int = 5,
    *,
    api_key: str | None = None,
    failed: list[str] | None = None,
) -> list[dict]:
    """Field-scoped volume search. Returns summaries including description.

    `failed`, a list the caller hands in, gets "google" for an answer other than
    200. A transport error raises and is not noted here.
    """
    query = f'intitle:"{title}"'
    if author:
        query += f' inauthor:"{author}"'
    resp = await outbound.fetch(
        client, "GET",
        VOLUMES_URL,
        params={"q": query, "maxResults": str(limit)},
        headers=_api_headers(api_key),
    )
    if resp.status_code != 200:
        logger.debug("Google Books search failed for %r: HTTP %d", query, resp.status_code)
        if failed is not None:
            failed.append("google")
        return []

    # synopsis.fetch_description catches only httpx.HTTPError, so a body this
    # cannot read (not JSON, or not an object) must stop here.
    try:
        results = []
        for item in objects(resp.json().get("items")):
            info = record(item.get("volumeInfo"))
            title = text(info.get("title"))
            if not title:
                continue
            names = title_match.names(title, text(info.get("subtitle")))
            results.append({
                "title": title,
                **({"work_title_with_subtitle": names[1]} if len(names) == 2 else {}),
                # Other identifiers (a library's number) may look like an ISBN.
                "isbns": texts([i.get("identifier") for i in objects(info.get("industryIdentifiers"))
                                if i.get("type") in ("ISBN_10", "ISBN_13")]),
                "authors": authors_svc.join_names(texts(info.get("authors"))),
                "description": text(info.get("description")),
            })
        return results
    except Exception:
        logger.debug("Google Books search: malformed response for %r", query, exc_info=True)
        return []


async def search_covers(
    title: str,
    author: str | None,
    client: httpx.AsyncClient,
    limit: int = 5,
    *,
    api_key: str | None = None,
) -> list[dict]:
    """Search Google Books for cover candidates."""
    query = title
    if author:
        query += f"+inauthor:{author.split(',')[0].split('&')[0].strip()}"
    resp = await outbound.fetch(
        client,
        "GET",
        VOLUMES_URL,
        params={"q": query, "maxResults": str(limit)},
        headers=_api_headers(api_key),
        timeout=10,
    )
    if resp.status_code != 200:
        logger.debug("Google Books cover search failed for %r: HTTP %d", query, resp.status_code)
        return []

    results = []
    for item in objects(record(resp.json()).get("items")):
        images = record(record(item.get("volumeInfo")).get("imageLinks"))
        thumb = text(images.get("thumbnail")) or text(images.get("smallThumbnail"))
        large = text(images.get("large")) or text(images.get("medium")) or thumb
        if thumb:
            results.append({
                "url": large.replace("http://", "https://"),
                "thumbnail": thumb.replace("http://", "https://"),
                "source": "Google Books",
            })
    return results


async def test_connection(api_key: str) -> dict:
    """Validate a key without returning provider response bodies or secrets."""
    if not _api_headers(api_key):
        return {"ok": False, "message": i18n.gettext("No API key configured")}
    if why := sendable.problem(api_key.strip()):
        return {"ok": False, "message": why}
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            resp = await outbound.fetch(
                client,
                "GET",
                VOLUMES_URL,
                params={"q": "isbn:9780140328721", "maxResults": "1"},
                headers=_api_headers(api_key),
            )
    except Exception:
        return {"ok": False, "message": i18n.gettext("Connection failed — check network")}

    if resp.status_code == 200:
        return {"ok": True, "message": i18n.gettext("Connected to Google Books")}
    # 400 belongs here, not in the generic branch: Google Books answers an
    # invalid key with 400 badRequest ("API key not valid"), never 401 or 403
    # (GOTCHAS G64) — shared with `lookup` as `_AUTH_STATUSES` so the two
    # cannot disagree about what counts as a rejection.
    if resp.status_code in _AUTH_STATUSES:
        return {"ok": False, "message": i18n.gettext("Google Books rejected the API key")}
    if resp.status_code == 429:
        return {"ok": False, "message": i18n.gettext("Google Books quota exceeded")}
    return {"ok": False, "message": i18n.gettext("Google Books returned HTTP %(code)s") % {"code": resp.status_code}}
