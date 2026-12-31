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

An ntfy title travels in the `X-Title` header, which HTTPX encodes as ASCII.
A title with any other character (a library name, the `·` separator) is sent
as one RFC 2047 encoded-word (`=?UTF-8?B?…?=`), which ntfy documents for
non-ASCII headers; an ASCII title is sent as it is. The webhook format carries
the title in its JSON body and is not encoded.

This module also decides which saved URLs a library's digest reaches
(`notify_targets`). The rule: every owner or member of that library with a
personal URL, then the server-wide URL only when `server_wide_reaches` — some
server admin (`users.is_server_admin = 1`) is an owner or member of that
library. Viewers are never targets. These helpers only read, on a connection
the caller passes, and log nothing; memberships are re-read on every call.

Each target carries the language its message is written in (`Target.locale`);
the texts themselves are in `notify_text`. Only the text changes with the
language: the webhook body is always `{"title", "message"}`.
"""
import base64
import logging
from typing import NamedTuple

import httpx

from app import i18n
from app.config import HTTP_TIMEOUT
from app.services import integration_url, notify_text
from app.services.url_origin import display as _target

logger = logging.getLogger(__name__)

FORMATS = ("ntfy", "webhook")

#: The one URL check (D18), shared with Audiobookshelf. Returns an error
#: message, or None for an http(s) URL with a host.
validate_url = integration_url.validate_http_url


def _ntfy_title(title: str) -> str:
    """Return `title` as an `X-Title` value: unchanged when ASCII, else one
    RFC 2047 base64 encoded-word, which ntfy decodes."""
    if title.isascii():
        return title
    return "=?UTF-8?B?" + base64.b64encode(title.encode("utf-8")).decode("ascii") + "?="


def server_wide_reaches(db, household_id: int) -> bool:
    """True when some server admin is an owner or member of the library, so
    the server-wide URL may carry that library's notifications."""
    row = db.execute(
        "SELECT EXISTS (SELECT 1 FROM household_members m "
        "JOIN users u ON u.id = m.user_id "
        "WHERE m.household_id = ? AND m.role IN ('owner', 'member') "
        "AND u.is_server_admin = 1)",
        (household_id,),
    ).fetchone()
    return bool(row[0])


class Target(NamedTuple):
    """One address a library's message goes to, and the language it is in."""
    url: str
    fmt: str
    locale: str


def person_locale(db, user_id: int) -> str:
    """The language for a message to one person (`i18n.person_locale`)."""
    row = db.execute("SELECT language FROM users WHERE id = ?", (user_id,)).fetchone()
    return i18n.person_locale(row["language"] if row else None)


def notify_targets(db, household_id: int) -> list[Target]:
    """The addresses a library's digest goes to.

    Each owner's and member's personal URL in ascending user id, then the
    server-wide URL when `server_wide_reaches`. A URL repeated (after
    `strip()`) is listed once; the first occurrence and its format win.

    Its language is that of the people who saved it. When they differ, and for
    a server-wide URL nobody saved as their own, it is `i18n.library_locale()`.
    """
    from app.database import get_setting
    from app.services import user_settings

    found = []  # (url, format, the person's language or None for the server-wide URL)
    for (uid,) in db.execute(
        "SELECT user_id FROM household_members "
        "WHERE household_id = ? AND role IN ('owner', 'member') ORDER BY user_id",
        (household_id,),
    ).fetchall():
        url = user_settings.get(db, uid, "notify_url")
        if url:
            found.append((url, user_settings.get(db, uid, "notify_format") or "ntfy",
                          person_locale(db, uid)))
    server_url = get_setting(db, "notify_url")
    if server_url and server_wide_reaches(db, household_id):
        found.append((server_url, get_setting(db, "notify_format") or "ntfy", None))

    formats: dict[str, str] = {}
    locales: dict[str, set[str]] = {}
    for url, fmt, locale in found:
        key = url.strip()
        if not key:
            continue
        formats.setdefault(key, fmt)
        spoken = locales.setdefault(key, set())
        if locale:
            spoken.add(locale)
    return [
        Target(url, fmt, next(iter(locales[url])) if len(locales[url]) == 1 else i18n.library_locale())
        for url, fmt in formats.items()
    ]


def library_label(db, household_id: int) -> str | None:
    """The library's name when the server has more than one, else None."""
    if db.execute("SELECT COUNT(*) FROM households").fetchone()[0] <= 1:
        return None
    row = db.execute("SELECT name FROM households WHERE id = ?", (household_id,)).fetchone()
    return row[0] if row else None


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
                    headers={"X-Title": _ntfy_title(title), "X-Tags": "books"},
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


async def send_test(url: str, fmt: str, locale: str) -> bool:
    """Send the fixed test notification in `locale`. True on 2xx; the response
    is not read."""
    title, message = notify_text.test_message(locale)
    return await send_notification(url, title, message, fmt)
