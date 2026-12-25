"""One check for a URL the server will send requests to (Households 2b, D18).

Shared by Audiobookshelf (the sync router and the settings router) and both
notification URLs (the server-wide one on the Lending card, and each member's
own on the Account page). It checks the scheme and the hostname, and nothing
else: no address-range check of any kind. Shelf is self-hosted, so LAN and
localhost endpoints are the normal case, and a home ntfy server is private
(G12; Dan's decision for the per-user notify URL).
"""

from urllib.parse import urlparse

import httpx

from app import i18n


def validate_http_url(url: str) -> str | None:
    """Return an error message, or None when `url` is an http(s) URL with a host.

    "With a host" means one the HTTP client can actually request: `urlparse`
    alone accepts a non-numeric or out-of-range port and a URL carrying a
    control character, and `httpx` then raises `InvalidURL` at send time,
    which is not an `httpx.HTTPError` (diff review B1). So the port is read,
    whitespace and control characters are refused, and `httpx.URL` parses it.
    """
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        return i18n.gettext("Invalid URL")
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return i18n.gettext("URL must use http:// or https://")
        if not parsed.hostname:
            return i18n.gettext("Invalid URL")
        parsed.port  # raises ValueError on a non-numeric or out-of-range port
        httpx.URL(url)
    except Exception:
        return i18n.gettext("Invalid URL")
    return None
