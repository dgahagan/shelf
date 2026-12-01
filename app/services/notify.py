"""Outbound notifications for loan reminders, price-drop digests and
release-radar digests (ntfy or generic JSON webhook).

Kept deliberately tiny: one send, two formats. A URL is either the server-wide
one (`settings.notify_url`, set by a server admin) or a member's own
(`user_settings.notify_url`, set on the Account page by an owner or member of
some library). Both are encrypted at rest — an ntfy topic URL is effectively a
credential. Because of that, anything this module logs about the URL names
only the delivery target's scheme and host — never the userinfo, the path, the
query, or an exception's string form, which for `httpx` errors commonly embeds
the request URL. This module's two `logger.warning` calls are the only log
lines about a notification URL; no route logs one (G76).

Both URLs are checked with `validate_url` on save and on test (D18): scheme
http or https and a hostname, private addresses allowed (G12). The send path
itself does not re-check, so a URL saved before the check existed still sends.
A test send (`send_test`) answers only True or False: nothing from the
target's response reaches the caller.
"""
import logging
from urllib.parse import urlsplit

import httpx

from app.config import HTTP_TIMEOUT
from app.services import integration_url

logger = logging.getLogger(__name__)

FORMATS = ("ntfy", "webhook")

#: The one URL check (D18), shared with Audiobookshelf. Returns an error
#: message, or None for an http(s) URL with a host.
validate_url = integration_url.validate_http_url


def _target(url: str) -> str:
    """Return `scheme://host[:port]` for `url`, safe to log — no userinfo, path
    or query.

    Deliberately not `netloc`: that carries `user:pass@`, and ntfy documents
    `https://user:pass@host/topic` for authenticated topics. `hostname` and
    `port` are the parsed halves without it.

    Both reads stay inside the `try`. `parts.port` raises `ValueError` on a
    non-numeric or out-of-range port, and this is called from inside
    `send_notification`'s `except` arm — a raise escaping here
    would break that function's "returns False" contract.
    """
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return "<unparseable url>"
    if not host:
        return "<unparseable url>"
    return f"{parts.scheme}://{host}:{port}" if port else f"{parts.scheme}://{host}"


async def send_notification(url: str, title: str, message: str, fmt: str = "ntfy") -> bool:
    """POST a notification. Returns True on 2xx, False otherwise (logged)."""
    if not url or fmt not in FORMATS:
        return False
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            if fmt == "ntfy":
                resp = await client.post(
                    url,
                    content=message.encode(),
                    headers={"X-Title": title, "X-Tags": "books"},
                )
            else:  # webhook
                resp = await client.post(url, json={"title": title, "message": message})
        if 200 <= resp.status_code < 300:
            return True
        logger.warning("Notification to %s returned %d", _target(url), resp.status_code)
        return False
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
        # InvalidURL is not an HTTPError: a URL saved before validation was
        # tightened must answer False, not raise into a route or a loop.
        logger.warning("Notification to %s failed: %s", _target(url), type(e).__name__)
        return False


async def send_test(url: str, fmt: str = "ntfy") -> bool:
    """Send the fixed test notification. True on 2xx; the response is not read."""
    return await send_notification(url, "Shelf test notification", "Loan reminders are working!", fmt)
