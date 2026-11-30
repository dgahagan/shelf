"""Exact-ISSN, publication-only fallback. Never follow a response's links."""

import json
import re
import unicodedata

import httpx

from app import config
from app.services import issn_portal, outbound, provider_result

MAX_RESPONSE_BYTES = 256 * 1024
MAX_TEXT_CHARS = 300
_ISSN = re.compile(r"[0-9]{4}-?[0-9]{3}[0-9Xx]\Z")
_HEADERS = {"Accept": "application/json", "User-Agent": "Shelf/1.0 (+https://github.com/dgahagan/shelf)"}


def _text(value, *, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid journal text")
    text = " ".join(unicodedata.normalize("NFC", value).split())[:MAX_TEXT_CHARS]
    if not text and required:
        raise ValueError("Missing journal title")
    return text or None


def _record(data, canonical):
    if not isinstance(data, dict) or data.get("status") != "ok" or data.get("message-type") != "journal":
        raise ValueError("Invalid journal envelope")
    message = data.get("message")
    if not isinstance(message, dict):
        raise ValueError("Invalid journal message")
    identifiers = message.get("ISSN")
    if not isinstance(identifiers, list) or not 1 <= len(identifiers) <= 16:
        raise ValueError("Missing journal identifiers")
    canonical_ids = []
    for value in identifiers:
        if not isinstance(value, str) or not _ISSN.fullmatch(value):
            raise ValueError("Malformed journal ISSN")
        identifier = issn_portal._canonical_issn(value)
        if identifier is None:
            raise ValueError("Invalid journal ISSN checksum")
        canonical_ids.append(identifier)
    title = _text(message.get("title"), required=True)
    publisher = _text(message.get("publisher"))
    if canonical not in canonical_ids:
        return None
    return {"title": title, "publisher": publisher, "issn": canonical,
            "series_name": title, "description": None, "language": None}


async def lookup(issn: str, client: httpx.AsyncClient) -> provider_result.ProviderResult:
    canonical = issn_portal._canonical_issn(issn)
    if canonical is None:
        return provider_result.no_match("crossref")
    try:
        response, content = await outbound.fetch_capped(
            client, config.crossref_journal_url().format(issn=canonical),
            max_bytes=MAX_RESPONSE_BYTES, headers=_HEADERS, timeout=10,
            follow_redirects=False, retries=0,
        )
    except Exception:
        return provider_result.transport_failed("crossref")
    if outbound.is_rate_limited(response):
        return provider_result.rate_limited("crossref", status=response.status_code)
    if response.status_code == 404:
        return provider_result.no_match("crossref", status=404)
    if response.status_code != 200 or content is None:
        return provider_result.transport_failed("crossref", status=response.status_code)
    try:
        record = _record(json.loads(content), canonical)
    except (ValueError, TypeError, RecursionError):
        return provider_result.transport_failed("crossref", status=response.status_code)
    if record is None:
        return provider_result.no_match("crossref", status=200)
    return provider_result.found("crossref", record, status=200)
